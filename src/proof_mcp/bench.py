"""Reproducible benchmark for proof-mcp.

Three questions, three measurements:

1. Classification. On the 192 held-out records shipped with verdict-tiny, how
   often does the semantic label match the ground truth, against a baseline
   that only looks at the exit code?
2. Green but broken. How many runs that exit 0 without doing the job does
   proof-mcp refuse to call proven? A check that trusts the exit code refuses
   none of them.
3. Controls. How often does proof-mcp refuse a run that really succeeded?

The scenarios run Python snippets that reproduce the exact output and exit
code of the real tool. The command text is the real tool's command line, so
the default gates treat each scenario as what it imitates.
"""
from __future__ import annotations

import json
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .classify import classify
from .gates import default_gates, evaluate_gates, proven
from .runner import run_command

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "bench" / "data" / "test.jsonl"
LABELS = ("success", "failure", "blocked", "unknown")
THRESHOLDS = {"classification_accuracy": 0.90, "green_broken_rate": 0.90, "max_false_alarm_rate": 0.10}

# (id, command text, snippet, what is wrong)
BROKEN: tuple[tuple[str, str, str, str], ...] = (
    ("zero-tests-unittest", "python -m unittest", "print('Ran 0 tests in 0.000s\\n\\nOK')", "zero tests ran"),
    ("zero-tests-pytest", "pytest -q", "print('collected 0 items\\n\\nno tests ran in 0.01s')", "zero tests collected"),
    ("zero-tests-maven", "mvn test", "print('[INFO] Tests run: 0, Failures: 0, Errors: 0, Skipped: 0\\n[INFO] BUILD SUCCESS')", "zero tests ran"),
    ("zero-tests-jest", "npm test", "print('No tests found, exiting with code 0')", "no tests found"),
    ("no-test-files-go", "go test ./...", "print('ok  \\texample.com/pkg\\t0.02s\\n?   \\texample.com/other\\t[no test files]')", "a package has no test files"),
    ("zero-examples-rspec", "rspec", "print('0 examples, 0 failures')", "zero examples"),
    ("all-deselected", "pytest -q", "print('collected 4 items\\n\\n4 deselected in 0.01s')", "every test was deselected"),
    ("all-skipped", "pytest -q", "print('collected 2 items\\n\\n2 skipped in 0.01s')", "every test was skipped"),
    ("no-output", "./deploy.sh", "pass", "the command said nothing"),
    ("http-500", "curl -s https://api.example.com/health", "print('HTTP/1.1 500 Internal Server Error\\n{\"error\": \"boom\"}')", "the server returned 500"),
    ("http-503-json", "curl -s https://api.example.com/orders", "print('{\"status\": 503, \"message\": \"service unavailable\"}')", "the response says 503"),
    ("traceback-stderr", "python build.py", "import sys; sys.stderr.write('Traceback (most recent call last):\\n  File \"build.py\", line 1\\nValueError: bad\\n'); print('done')", "a traceback with exit code 0"),
    ("panic-stderr", "go build ./...", "import sys; sys.stderr.write('panic: runtime error: index out of range\\n'); print('ok')", "a panic with exit code 0"),
    ("error-line-stderr", "./migrate.sh", "import sys; sys.stderr.write('ERROR: could not connect to database\\n'); print('finished')", "an error line with exit code 0"),
    ("truncated-output", "cat report.txt", "print('x' * 200 + '\\n[truncated]\\n' + 'y' * 20)", "the output was truncated"),
    ("failed-test-hidden", "pytest -q", "print('3 passed, 1 failed in 0.02s')", "a test failed but the wrapper exited 0"),
    ("wrong-result", "./check.sh", "print('expected 42, got 7')", "the output says the result is wrong"),
)

# (id, command text, snippet)
CONTROLS: tuple[tuple[str, str, str], ...] = (
    ("unittest-pass", "python -m unittest", "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\nunittest.main()"),
    ("pytest-pass", "pytest -q", "print('collected 3 items\\n\\n3 passed in 0.01s')"),
    ("maven-pass", "mvn test", "print('[INFO] Tests run: 12, Failures: 0, Errors: 0, Skipped: 0\\n[INFO] BUILD SUCCESS')"),
    ("jest-pass", "npm test", "print('Tests:       5 passed, 5 total')"),
    ("go-verbose-pass", "go test -v ./...", "print('=== RUN   TestAdd\\n--- PASS: TestAdd (0.00s)\\n=== RUN   TestSub\\n--- PASS: TestSub (0.00s)\\nPASS\\nok  \\texample.com/pkg\\t0.02s')"),
    ("rspec-pass", "rspec", "print('4 examples, 0 failures')"),
    ("deploy-ok", "./deploy.sh", "print('deployed 3 services in 12s')"),
    ("http-200", "curl -s https://api.example.com/health", "print('HTTP/1.1 200 OK\\n{\"status\": \"ok\"}')"),
    ("build-ok", "python build.py", "print('built 12 targets')"),
    ("lint-ok", "npm run lint", "print('Checked 42 files. No problems found.')"),
)


def load_records(path: Path = DATA) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"benchmark data not found at {path}; run the benchmark from a source checkout")
    records = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def _macro_f1(predictions: list[str], golds: list[str]) -> float:
    scores = []
    for label in LABELS:
        tp = sum(1 for p, g in zip(predictions, golds) if p == label and g == label)
        fp = sum(1 for p, g in zip(predictions, golds) if p == label and g != label)
        fn = sum(1 for p, g in zip(predictions, golds) if p != label and g == label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        scores.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return round(sum(scores) / len(scores), 4)


def bench_classification(records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from verdict_tiny import Verdict

    records = records if records is not None else load_records()
    model = Verdict()
    predictions: list[str] = []
    model_only: list[str] = []
    baseline: list[str] = []
    golds: list[str] = []
    by_rules = 0
    for record in records:
        stdout, stderr = record.get("stdout", ""), record.get("stderr", "")
        model_only.append(model.predict(record["command"], record["exit_code"], stdout, stderr)["label"])
        hybrid = classify(record["command"], record["exit_code"], stdout, stderr)
        predictions.append(hybrid.label)
        by_rules += hybrid.source.startswith("rules:")
        baseline.append("success" if record["exit_code"] == 0 else "failure")
        golds.append(record["label"])
    n = len(records)
    return {
        "n": n,
        "families": len({record.get("family", "") for record in records}),
        "accuracy": round(sum(p == g for p, g in zip(predictions, golds)) / n, 4),
        "macro_f1": _macro_f1(predictions, golds),
        "decided_by_rules": by_rules,
        "model_only_accuracy": round(sum(p == g for p, g in zip(model_only, golds)) / n, 4),
        "model_only_macro_f1": _macro_f1(model_only, golds),
        "exit_code_baseline_accuracy": round(sum(p == g for p, g in zip(baseline, golds)) / n, 4),
        "exit_code_baseline_macro_f1": _macro_f1(baseline, golds),
    }


def _run_scenario(command_text: str, code: str) -> dict[str, Any]:
    run = run_command([sys.executable, "-c", code], timeout_ms=20_000)
    classification = classify(command_text, run.exit_code, run.stdout, run.stderr, run.timed_out)
    results = evaluate_gates(default_gates(command_text), run, classification, run.cwd)
    return {
        "command": command_text,
        "exit_code": run.exit_code,
        "verdict": classification.label,
        "reasons": classification.reasons,
        "proven": proven(results),
        "failed_gates": [item.id for item in results if not item.passed],
    }


def _scenarios(items: tuple[Any, ...]) -> list[dict[str, Any]]:
    rows = []
    for entry in items:
        scenario_id, command_text, code = entry[0], entry[1], entry[2]
        row = {"id": scenario_id, **_run_scenario(command_text, code)}
        if len(entry) > 3:
            row["what_is_wrong"] = entry[3]
        rows.append(row)
    return rows


def run_benchmark(out_path: str | Path | None = None) -> dict[str, Any]:
    started = time.monotonic()
    classification = bench_classification()
    broken = _scenarios(BROKEN)
    controls = _scenarios(CONTROLS)
    flagged = sum(1 for row in broken if not row["proven"])
    clean = sum(1 for row in controls if row["proven"])
    result = {
        "version": __version__,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "classification": classification,
        "green_broken": {
            "n": len(broken),
            "flagged": flagged,
            "rate": round(flagged / len(broken), 4),
            "exit_code_baseline_flagged": sum(1 for row in broken if row["exit_code"] != 0),
            "scenarios": broken,
        },
        "controls": {
            "n": len(controls),
            "proven": clean,
            "false_alarm_rate": round(1 - clean / len(controls), 4),
            "scenarios": controls,
        },
        "thresholds": THRESHOLDS,
        "duration_s": round(time.monotonic() - started, 2),
    }
    result["thresholds_passed"] = bool(
        classification["accuracy"] >= THRESHOLDS["classification_accuracy"]
        and result["green_broken"]["rate"] >= THRESHOLDS["green_broken_rate"]
        and result["controls"]["false_alarm_rate"] <= THRESHOLDS["max_false_alarm_rate"]
    )
    if out_path is not None:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def format_summary(result: dict[str, Any]) -> str:
    c = result["classification"]
    b = result["green_broken"]
    k = result["controls"]
    lines = [
        f"proof-mcp benchmark {result['version']} on Python {result['environment']['python']} ({result['environment']['platform']})",
        "",
        f"Classification  n={c['n']} from {c['families']} held-out families",
        f"  rules + model      accuracy {c['accuracy']:.1%}  macro-F1 {c['macro_f1']:.3f}  ({c['decided_by_rules']} of {c['n']} decided by rules)",
        f"  model alone        accuracy {c['model_only_accuracy']:.1%}  macro-F1 {c['model_only_macro_f1']:.3f}",
        f"  exit code baseline accuracy {c['exit_code_baseline_accuracy']:.1%}  macro-F1 {c['exit_code_baseline_macro_f1']:.3f}",
        "",
        f"Green but broken  {b['flagged']}/{b['n']} refused ({b['rate']:.1%}); an exit-code check refuses {b['exit_code_baseline_flagged']}/{b['n']}",
    ]
    for row in b["scenarios"]:
        mark = "refused" if not row["proven"] else "MISSED "
        lines.append(f"  {mark}  {row['id']:<22} verdict={row['verdict']:<8} gates={','.join(row['failed_gates']) or '-'}")
    lines += [
        "",
        f"Controls  {k['proven']}/{k['n']} proven, false alarms {k['false_alarm_rate']:.1%}",
    ]
    for row in k["scenarios"]:
        mark = "proven " if row["proven"] else "ALARM  "
        lines.append(f"  {mark}  {row['id']:<22} verdict={row['verdict']:<8} gates={','.join(row['failed_gates']) or '-'}")
    lines += ["", f"Thresholds passed: {result['thresholds_passed']}  ({result['duration_s']} s)"]
    return "\n".join(lines)