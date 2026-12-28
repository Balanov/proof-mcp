"""Acceptance gates: the claims a run has to satisfy before it counts as proven.

Every gate is deterministic and returns a reason. Proof is fail-closed: an
unknown gate kind, a missing test count, a timeout or an unknown verdict all
mean "not proven".
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .classify import ERROR_MARKER, HTTP_ERROR, TRUNCATED, Classification
from .runner import RunResult

SEVERITIES = ("blocking", "advisory")

EXT = r"(?:\.(?:exe|cmd|bat))?"
Q = r"[\"']?"
TEST_RUNNER = re.compile(
    r"(?:^|[\s\\/\"'])(?:pytest|py\.test|unittest|jest|vitest|mocha|ava|rspec|phpunit|ctest|tox|nox|"
    rf"npm{EXT}{Q}\s+(?:run\s+)?test|yarn{EXT}{Q}\s+test|pnpm{EXT}{Q}\s+test|go{EXT}{Q}\s+test|node{EXT}{Q}\s+--test|cargo{EXT}{Q}\s+(?:nextest|test)|"
    rf"dotnet{EXT}{Q}\s+test|mvn{EXT}{Q}(?:\s+\S+)*\s+test|gradlew?{EXT}{Q}(?:\s+\S+)*\s+test|bazel{EXT}{Q}\s+test|"
    rf"make{EXT}{Q}\s+(?:check|test)){Q}(?:\s|$)",
    re.IGNORECASE,
)

COLLECTED = re.compile(r"collected\s+(\d+)\s+items?", re.IGNORECASE)
DESELECTED = re.compile(r"(\d+)\s+deselected", re.IGNORECASE)
SKIPPED = re.compile(r"(\d+)\s+skipped", re.IGNORECASE)
JEST_LINE = re.compile(r"^\s*Tests:\s+(.*)$", re.IGNORECASE | re.MULTILINE)
GO_CASES = re.compile(r"^\s*--- (?:PASS|FAIL|SKIP): \w+", re.IGNORECASE | re.MULTILINE)
NODE_TESTS = re.compile(r"^\s*[ℹi]\s+tests\s+(\d+)", re.IGNORECASE | re.MULTILINE)
NODE_CASES = re.compile(r"^\s*[✔✓✖✗]\s+\S", re.MULTILINE)
TAP_TESTS = re.compile(r"^#\s+tests\s+(\d+)", re.MULTILINE)
TAP_CASES = re.compile(r"^\s*(?:ok|not ok)\s+\d+\b", re.MULTILINE)
GO_OK = re.compile(r"^ok\s+\S+\s+[0-9.]+s\b", re.MULTILINE)
DOTNET = re.compile(r"Failed:\s*(\d+),\s*Passed:\s*(\d+)", re.IGNORECASE)
COUNT_PATTERNS = (
    re.compile(r"\bran\s+(\d+)\s+tests?\b", re.IGNORECASE),
    re.compile(r"tests run:\s*(\d+)", re.IGNORECASE),
    re.compile(r"(\d+)\s+examples?,\s+\d+\s+failures?", re.IGNORECASE),
    re.compile(r"\b(\d+)\s+tests?\s+(?:passed|run|completed|found)\b", re.IGNORECASE),
    re.compile(r"\b(\d+)\s+tests?\s+(?:failed|skipped|total)\b", re.IGNORECASE),
)


class GateError(ValueError):
    """A gate definition is not valid."""


@dataclass
class Gate:
    id: str
    kind: str
    severity: str = "blocking"
    params: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> "Gate":
        if not isinstance(raw, dict):
            raise GateError("a gate must be an object")
        gate_id = raw.get("id")
        kind = raw.get("kind")
        severity = raw.get("severity", "blocking")
        if not isinstance(gate_id, str) or not gate_id.strip():
            raise GateError("a gate needs a non-empty id")
        if not isinstance(kind, str) or not kind.strip():
            raise GateError(f"gate {gate_id!r} needs a kind")
        if severity not in SEVERITIES:
            raise GateError(f"gate {gate_id!r} has unknown severity {severity!r}")
        params = raw.get("params", {})
        if not isinstance(params, dict):
            raise GateError(f"gate {gate_id!r} params must be an object")
        return cls(gate_id.strip(), kind.strip(), severity, params)


@dataclass
class GateResult:
    id: str
    kind: str
    severity: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def count_tests(text: str) -> int | None:
    """How many tests a runner reported as executed. None when the output says nothing about it."""
    text = text or ""
    collected = COLLECTED.search(text)
    if collected:
        total = int(collected.group(1))
        total -= sum(int(value) for value in DESELECTED.findall(text))
        total -= sum(int(value) for value in SKIPPED.findall(text))
        return max(total, 0)
    dotnet = DOTNET.search(text)
    if dotnet:
        return int(dotnet.group(1)) + int(dotnet.group(2))
    jest = JEST_LINE.search(text)
    if jest:
        passed = re.search(r"(\d+)\s+passed", jest.group(1))
        failed = re.search(r"(\d+)\s+failed", jest.group(1))
        if passed or failed:
            return int(passed.group(1) if passed else 0) + int(failed.group(1) if failed else 0)
    for pattern in COUNT_PATTERNS:
        matches = pattern.findall(text)
        if matches:
            return max(int(value) for value in matches)
    cases = GO_CASES.findall(text)
    if cases:
        return len(cases)
    node = NODE_TESTS.search(text)
    if node:
        return int(node.group(1))
    node_cases = NODE_CASES.findall(text)
    if node_cases:
        return len(node_cases)
    tap = TAP_TESTS.search(text)
    if tap:
        return int(tap.group(1))
    tap_cases = TAP_CASES.findall(text)
    if tap_cases:
        return len(tap_cases)
    ok_lines = GO_OK.findall(text)
    if ok_lines:
        return len(ok_lines)
    return None


def looks_like_test_command(command: str) -> bool:
    return bool(TEST_RUNNER.search(command or ""))


def _result(gate: Gate, passed: bool, detail: str) -> GateResult:
    return GateResult(gate.id, gate.kind, gate.severity, passed, detail)


def _stream(run: RunResult, name: str) -> str:
    if name == "stdout":
        return run.stdout
    if name == "stderr":
        return run.stderr
    return f"{run.stdout}\n{run.stderr}"


def _verdict_is(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    labels = gate.params.get("labels", ["success"])
    if not isinstance(labels, list):
        labels = [labels]
    if classification.label in labels:
        return _result(gate, True, f"verdict is {classification.label} (confidence {classification.confidence})")
    return _result(gate, False, f"verdict is {classification.label}, expected one of {labels}")


def _exit_code_is(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    codes = gate.params.get("codes", [0])
    if not isinstance(codes, list):
        codes = [codes]
    if run.timed_out:
        return _result(gate, False, "command timed out, there is no exit code")
    if run.exit_code in codes:
        return _result(gate, True, f"exit code is {run.exit_code}")
    return _result(gate, False, f"exit code is {run.exit_code}, expected one of {codes}")


def _contains(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    value = str(gate.params.get("value", ""))
    text = _stream(run, str(gate.params.get("stream", "both")))
    found = value.lower() in text.lower() if gate.params.get("ignore_case", True) else value in text
    if found:
        return _result(gate, True, f"found {value!r}")
    return _result(gate, False, f"{value!r} is not in the output")


def _not_contains(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    result = _contains(gate, run, classification, cwd)
    if result.passed:
        return _result(gate, False, f"{gate.params.get('value', '')!r} is in the output")
    return _result(gate, True, f"{gate.params.get('value', '')!r} is absent")


def _matches(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    pattern = str(gate.params.get("pattern", ""))
    if not pattern:
        return _result(gate, False, "gate has no pattern")
    flags = re.IGNORECASE if gate.params.get("ignore_case", True) else 0
    try:
        found = re.search(pattern, _stream(run, str(gate.params.get("stream", "both"))), flags) is not None
    except re.error as exc:
        return _result(gate, False, f"invalid pattern: {exc}")
    return _result(gate, found, f"pattern {pattern!r} {'matched' if found else 'did not match'}")


def _not_empty(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    if (run.stdout + run.stderr).strip():
        return _result(gate, True, "the command produced output")
    return _result(gate, False, "the command produced no output")


def _tests_ran(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    minimum = int(gate.params.get("min", 1))
    count = count_tests(f"{run.stdout}\n{run.stderr}")
    if count is None:
        return _result(gate, False, "could not find a test count in the output")
    if count >= minimum:
        return _result(gate, True, f"{count} tests ran")
    return _result(gate, False, f"{count} tests ran, expected at least {minimum}")


def _no_error_markers(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    match = ERROR_MARKER.search(f"{run.stdout}\n{run.stderr}")
    if match:
        line = next((item for item in match.group(0).splitlines() if item.strip()), match.group(0))
        return _result(gate, False, f"error marker in output: {line.strip()[:80]!r}")
    return _result(gate, True, "no error markers in the output")


def _no_server_errors(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    match = HTTP_ERROR.search(f"{run.stdout}\n{run.stderr}")
    if match:
        return _result(gate, False, f"server error status in output: {match.group(0).strip()[:60]!r}")
    return _result(gate, True, "no server error status in the output")


def _output_not_truncated(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    if run.stdout_truncated or run.stderr_truncated:
        return _result(gate, False, "the runner truncated the captured output")
    match = TRUNCATED.search(f"{run.stdout}\n{run.stderr}")
    if match:
        return _result(gate, False, f"the output says it was truncated: {match.group(0)!r}")
    return _result(gate, True, "the output is complete")


def _no_secrets(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    from mcp_attest.evidence import SECRET_PATTERNS

    text = f"{run.stdout}\n{run.stderr}"
    found = [name for name, pattern in SECRET_PATTERNS if pattern.search(text)]
    if found:
        return _result(gate, False, "secrets in output: " + ", ".join(found))
    return _result(gate, True, "no secrets in the output")


def _duration_max(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    limit = int(gate.params.get("max_ms", 0))
    if limit > 0 and run.duration_ms <= limit:
        return _result(gate, True, f"took {run.duration_ms} ms, budget {limit} ms")
    return _result(gate, False, f"took {run.duration_ms} ms, budget {limit} ms")


def _stdout_bytes_min(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    minimum = int(gate.params.get("min_bytes", 1))
    if run.stdout_bytes >= minimum:
        return _result(gate, True, f"stdout is {run.stdout_bytes} bytes, minimum {minimum}")
    return _result(gate, False, f"stdout is {run.stdout_bytes} bytes, minimum {minimum}")


def _file_exists(gate: Gate, run: RunResult, classification: Classification, cwd: str) -> GateResult:
    raw = gate.params.get("path")
    if not isinstance(raw, str) or not raw:
        return _result(gate, False, "gate has no path")
    path = Path(cwd) / raw
    if path.exists():
        return _result(gate, True, f"{raw} exists")
    return _result(gate, False, f"{raw} does not exist")


HANDLERS: dict[str, Callable[[Gate, RunResult, Classification, str], GateResult]] = {
    "verdict_is": _verdict_is,
    "exit_code_is": _exit_code_is,
    "output_contains": _contains,
    "output_not_contains": _not_contains,
    "output_matches": _matches,
    "output_not_empty": _not_empty,
    "tests_ran": _tests_ran,
    "no_error_markers": _no_error_markers,
    "no_server_errors": _no_server_errors,
    "output_not_truncated": _output_not_truncated,
    "no_secrets": _no_secrets,
    "duration_ms_max": _duration_max,
    "stdout_bytes_min": _stdout_bytes_min,
    "file_exists": _file_exists,
}


def default_gates(command: str) -> list[Gate]:
    """The claims a command has to satisfy before anyone may call the task done."""
    gates = [
        Gate("verdict-success", "verdict_is", "blocking", {"labels": ["success"]}),
        Gate("exit-zero", "exit_code_is", "blocking", {"codes": [0]}),
        Gate("output-not-empty", "output_not_empty", "blocking", {}),
        Gate("no-error-markers", "no_error_markers", "blocking", {}),
        Gate("no-server-errors", "no_server_errors", "blocking", {}),
        Gate("output-not-truncated", "output_not_truncated", "blocking", {}),
    ]
    if looks_like_test_command(command):
        gates.append(Gate("tests-ran", "tests_ran", "blocking", {"min": 1}))
    return gates


def evaluate_gates(
    gates: list[Gate],
    run: RunResult,
    classification: Classification,
    cwd: str = ".",
) -> list[GateResult]:
    results: list[GateResult] = []
    for gate in gates:
        handler = HANDLERS.get(gate.kind)
        if handler is None:
            results.append(_result(gate, False, f"unknown gate kind {gate.kind!r}"))
            continue
        try:
            results.append(handler(gate, run, classification, cwd))
        except Exception as exc:  # a broken gate must never read as proof
            results.append(_result(gate, False, f"gate raised {type(exc).__name__}: {exc}"))
    return results


def proven(results: list[GateResult]) -> bool:
    return all(item.passed for item in results if item.severity == "blocking")