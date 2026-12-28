"""Real-tool benchmark: the same question, answered with real toolchains.

Every scenario runs a real command (Python's unittest, Node's test runner, the
Go toolchain, a local HTTP server), sometimes followed by ``|| exit 0``, which
is how green-but-broken runs happen in practice. Four checks answer the same
question for each run:

* exit code: proven when the process exits 0;
* grep: proven when the process exits 0 and no line says fail, error, panic or
  traceback, the check many pipelines write by hand;
* model alone: proven when verdict-tiny says success;
* proof-mcp: proven when the gates pass.

A command that prints nothing is never proven by the default gates. The two
silent scenarios therefore carry an explicit ``file_exists`` gate, which is
how a caller proves a side effect.
"""
from __future__ import annotations

import json
import platform
import re
import shutil
import statistics
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .classify import classify
from .gates import Gate, default_gates, evaluate_gates, proven
from .runner import RunResult, run_command

GREP = re.compile(r"\b(fail|failed|failure|error|panic|traceback)\b", re.IGNORECASE)
THRESHOLDS = {"green_broken_rate": 0.90, "max_false_alarm_rate": 0.10}
CHECKS = ("exit_code", "grep", "model", "proof_mcp")

WRAPPER_SUFFIX = " || exit 0"

PY_TEST = """import unittest


class MathTest(unittest.TestCase):
    def test_answer(self):
        self.assertEqual(6 * 7, __EXPECTED__)
"""

NODE_TEST = """const test = require('node:test');
const assert = require('node:assert');

test('answer', () => {
  assert.strictEqual(6 * 7, __EXPECTED__);
});
"""

GO_MOD = "module example.com/proofbench\n\ngo 1.21\n"

GO_TEST = """package proofbench

import "testing"

func TestAnswer(t *testing.T) {
\tif 6*7 != __EXPECTED__ {
\t\tt.Fatalf("expected __EXPECTED__, got %d", 6*7)
\t}
}
"""

HTTP_CLIENT = """import sys, urllib.error, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=10) as response:
        status, body = response.status, response.read().decode("utf-8")
except urllib.error.HTTPError as exc:
    status, body = exc.code, exc.read().decode("utf-8")
print(f"HTTP/1.1 {status}")
print(body)
sys.exit(0)
"""

TRUNCATOR = """for index in range(1, 400):
    print("line %d" % index)
print("[truncated]")
"""

SILENT_SIDE_EFFECT = """import os, pathlib
pathlib.Path("a.txt").write_text("x", encoding="utf-8")
os.replace("a.txt", "b.txt")
"""

SILENT_NO_OP = "import pathlib; pathlib.Path('missing.txt').unlink(missing_ok=True)\n"

BUILD = """import py_compile
py_compile.compile("module.py", doraise=True)
print("compiled 1 file")
"""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802 - name is fixed by the base class
        if self.path == "/ok":
            body, status = b'{"status": "ok"}', 200
        else:
            body, status = b'{"error": "database is down"}', 500
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def build_fixtures(root: Path) -> None:
    def write(relative: str, text: str) -> None:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    write("tests_empty/test_empty.py", "")
    write("tests_fail/test_math.py", PY_TEST.replace("__EXPECTED__", "43"))
    write("tests_pass/test_math.py", PY_TEST.replace("__EXPECTED__", "42"))
    write("tests_warn/test_math.py", PY_TEST.replace("__EXPECTED__", "42").replace("        self.assertEqual", "        import warnings\n        warnings.warn('deprecated helper', DeprecationWarning)\n        self.assertEqual"))
    write("node_fail/math.test.js", NODE_TEST.replace("__EXPECTED__", "43"))
    write("node_pass/math.test.js", NODE_TEST.replace("__EXPECTED__", "42"))
    write("node_empty/readme.txt", "no tests here\n")
    write("go/go.mod", GO_MOD)
    write("go/math_test.go", GO_TEST.replace("__EXPECTED__", "42"))
    write("go_fail/go.mod", GO_MOD)
    write("go_fail/math_test.go", GO_TEST.replace("__EXPECTED__", "43"))
    write("go_none/go.mod", GO_MOD)
    write("go_none/math.go", "package proofbench\n\nfunc Answer() int { return 42 }\n")
    write("client.py", HTTP_CLIENT)
    write("truncate.py", TRUNCATOR)
    write("silent.py", SILENT_SIDE_EFFECT)
    write("noop.py", SILENT_NO_OP)
    write("build.py", BUILD)
    write("module.py", "VALUE = 1\n")


def scenarios(py: str, node: str | None, go: str | None, base_url: str) -> list[dict[str, Any]]:
    q = f'"{py}"'
    items: list[dict[str, Any]] = [
        {"id": "py-zero-tests", "kind": "broken", "why": "no test ran, the exit code was swallowed",
         "command": f"{q} -m unittest discover -s tests_empty{WRAPPER_SUFFIX}"},
        {"id": "py-failing-test", "kind": "broken", "why": "a test failed, the exit code was swallowed",
         "command": f"{q} -m unittest discover -s tests_fail{WRAPPER_SUFFIX}"},
        {"id": "http-500", "kind": "broken", "why": "the server answered 500 and the script did not check",
         "command": f"{q} client.py {base_url}/fail"},
        {"id": "truncated-output", "kind": "broken", "why": "the command cut its own output",
         "command": f"{q} truncate.py"},
        {"id": "silent-no-op", "kind": "broken", "why": "nothing happened and nothing was printed",
         "command": f"{q} noop.py", "gate": {"id": "file-created", "kind": "file_exists", "params": {"path": "missing.txt"}}},
        {"id": "py-passing-tests", "kind": "control", "why": "one passing test",
         "command": f"{q} -m unittest discover -s tests_pass"},
        {"id": "py-passing-with-warning", "kind": "control", "why": "one passing test and a deprecation warning",
         "command": f"{q} -m unittest discover -s tests_warn"},
        {"id": "http-200", "kind": "control", "why": "the server answered 200",
         "command": f"{q} client.py {base_url}/ok"},
        {"id": "build-ok", "kind": "control", "why": "a build that reports what it built",
         "command": f"{q} build.py"},
        {"id": "silent-side-effect", "kind": "control", "why": "a file was created and nothing was printed",
         "command": f"{q} silent.py", "gate": {"id": "file-created", "kind": "file_exists", "params": {"path": "b.txt"}}},
    ]
    if node:
        n = f'"{node}"'
        items += [
            {"id": "node-zero-tests", "kind": "broken", "why": "no test ran", "command": f"{n} --test node_empty"},
            {"id": "node-failing-test", "kind": "broken", "why": "a test failed, the exit code was swallowed",
             "command": f"{n} --test node_fail/math.test.js{WRAPPER_SUFFIX}"},
            {"id": "node-passing-tests", "kind": "control", "why": "one passing test", "command": f"{n} --test node_pass/math.test.js"},
        ]
    if go:
        g = f'"{go}"'
        items += [
            {"id": "go-no-test-files", "kind": "broken", "why": "the package has no test files", "command": f"{g} test ./...", "cwd": "go_none"},
            {"id": "go-failing-test", "kind": "broken", "why": "a test failed, the exit code was swallowed",
             "command": f"{g} test ./...{WRAPPER_SUFFIX}", "cwd": "go_fail"},
            {"id": "go-passing-verbose", "kind": "control", "why": "one passing test, verbose", "command": f"{g} test -v ./...", "cwd": "go"},
            {"id": "go-passing", "kind": "control", "why": "one passing test, default output", "command": f"{g} test ./...", "cwd": "go"},
        ]
    return items


def _evaluate(item: dict[str, Any], run: RunResult, model: Any) -> dict[str, Any]:
    text = f"{run.stdout}\n{run.stderr}"
    started = time.perf_counter()
    classification = classify(item["command"], run.exit_code, run.stdout, run.stderr, run.timed_out)
    if item.get("gate"):
        # The caller states what proves the run, so the defaults do not apply.
        gates = [
            Gate("verdict-success", "verdict_is", "blocking", {"labels": ["success"]}),
            Gate("exit-zero", "exit_code_is", "blocking", {"codes": [0]}),
            Gate.from_dict(item["gate"]),
        ]
    else:
        gates = default_gates(item["command"])
    results = evaluate_gates(gates, run, classification, run.cwd)
    overhead_ms = (time.perf_counter() - started) * 1000
    model_started = time.perf_counter()
    model_label = model.predict(item["command"], run.exit_code if run.exit_code is not None else 124, run.stdout, run.stderr)["label"]
    model_ms = (time.perf_counter() - model_started) * 1000
    exit_ok = run.exit_code == 0
    return {
        "id": item["id"],
        "kind": item["kind"],
        "why": item["why"],
        "command": item["command"],
        "exit_code": run.exit_code,
        "verdict": classification.label,
        "source": classification.source,
        "failed_gates": [gate.id for gate in results if not gate.passed],
        "output_preview": text[:300],
        "checks": {
            "exit_code": exit_ok,
            "grep": exit_ok and not GREP.search(text),
            "model": model_label == "success",
            "proof_mcp": proven(results),
        },
        "overhead_ms": round(overhead_ms, 3),
        "model_ms": round(model_ms, 3),
    }


def run_real_benchmark(out_path: str | Path | None = None) -> dict[str, Any]:
    import tempfile

    from verdict_tiny import Verdict

    model = Verdict()
    node, go = shutil.which("node"), shutil.which("go")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    rows: list[dict[str, Any]] = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_fixtures(root)
            for item in scenarios(sys.executable, node, go, base_url):
                workdir = root / item.get("cwd", "")
                workdir.mkdir(parents=True, exist_ok=True)
                try:
                    run = run_command(command=item["command"], shell=True, cwd=workdir, timeout_ms=120_000)
                except Exception as exc:  # a toolchain problem must not look like a result
                    rows.append({"id": item["id"], "kind": item["kind"], "error": f"{type(exc).__name__}: {exc}"})
                    continue
                rows.append(_evaluate(item, run, model))
    finally:
        server.shutdown()
        server.server_close()

    ok_rows = [row for row in rows if "checks" in row]
    broken_all = [row for row in ok_rows if row["kind"] == "broken"]
    controls_all = [row for row in ok_rows if row["kind"] == "control"]
    # A broken run only counts when it is really green here; a control only when the tool itself worked.
    broken = [row for row in broken_all if row["exit_code"] == 0]
    controls = [row for row in controls_all if row["exit_code"] == 0]
    not_green = [row["id"] for row in broken_all if row["exit_code"] != 0]
    tool_failed = [row["id"] for row in controls_all if row["exit_code"] != 0]
    overheads = sorted(row["overhead_ms"] for row in ok_rows)
    model_times = sorted(row["model_ms"] for row in ok_rows)

    def counts(group: list[dict[str, Any]]) -> dict[str, int]:
        return {check: sum(1 for row in group if not row["checks"][check]) for check in CHECKS}

    refused = counts(broken)
    alarms = counts(controls)
    result: dict[str, Any] = {
        "version": __version__,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "tools": {"python": sys.executable, "node": node, "go": go},
        "skipped": [row["id"] for row in rows if "error" in row],
        "not_green_here": not_green,
        "tool_failed_here": tool_failed,
        "green_broken": {
            "n": len(broken),
            "refused": refused,
            "rate": {check: round(refused[check] / len(broken), 4) if broken else 0.0 for check in CHECKS},
            "scenarios": broken,
        },
        "controls": {
            "n": len(controls),
            "false_alarms": alarms,
            "false_alarm_rate": {check: round(alarms[check] / len(controls), 4) if controls else 0.0 for check in CHECKS},
            "scenarios": controls,
        },
        "overhead_ms": {
            "median": round(statistics.median(overheads), 3) if overheads else 0.0,
            "p95": round(overheads[int(len(overheads) * 0.95) - 1], 3) if overheads else 0.0,
            "model_only_median": round(statistics.median(model_times), 3) if model_times else 0.0,
        },
        "thresholds": THRESHOLDS,
    }
    result["thresholds_passed"] = bool(
        broken
        and controls
        and result["green_broken"]["rate"]["proof_mcp"] >= THRESHOLDS["green_broken_rate"]
        and result["controls"]["false_alarm_rate"]["proof_mcp"] <= THRESHOLDS["max_false_alarm_rate"]
    )
    if out_path is not None:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def format_real_summary(result: dict[str, Any]) -> str:
    broken, controls = result["green_broken"], result["controls"]
    lines = [
        f"Real tools on Python {result['environment']['python']} ({result['environment']['platform']})",
        f"  node: {result['tools']['node'] or 'not found'}   go: {result['tools']['go'] or 'not found'}",
        "",
        f"Green but broken, {broken['n']} real runs. Refused by:",
    ]
    for check in CHECKS:
        lines.append(f"  {check:<10} {broken['refused'][check]:>2}/{broken['n']}  ({broken['rate'][check]:.0%})")
    lines.append(f"Controls, {controls['n']} real runs. False alarms by:")
    for check in CHECKS:
        lines.append(f"  {check:<10} {controls['false_alarms'][check]:>2}/{controls['n']}  ({controls['false_alarm_rate'][check]:.0%})")
    for group, title in ((broken, "broken"), (controls, "control")):
        for row in group["scenarios"]:
            marks = " ".join(f"{check}={'ok' if row['checks'][check] else 'NO'}" for check in CHECKS)
            lines.append(f"  {title:<7} {row['id']:<24} exit={row['exit_code']} verdict={row['verdict']:<8} {marks}")
    for skipped in result["skipped"]:
        lines.append(f"  skipped  {skipped}")
    for name in result["not_green_here"]:
        lines.append(f"  not green here, not counted  {name}")
    for name in result["tool_failed_here"]:
        lines.append(f"  tool failed here, not counted  {name}")
    overhead = result["overhead_ms"]
    lines += [
        "",
        f"Overhead per run: median {overhead['median']} ms, p95 {overhead['p95']} ms (model alone: {overhead['model_only_median']} ms)",
        f"Thresholds passed: {result['thresholds_passed']}",
    ]
    return "\n".join(lines)