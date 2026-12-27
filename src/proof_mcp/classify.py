"""Semantic outcome classification with deterministic reasons.

The label comes from the Verdict model, a 197 KB local classifier shipped by
``verdict-tiny``. The reasons come from regular expressions, so every verdict
can be explained without a model in the loop. The classification is advisory:
the gates decide what is proven.
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any

ZERO_TESTS = re.compile(
    r"collected 0 items|no tests ran|no tests found|\bran 0 tests\b|tests run:\s*0\b|no test files|"
    r"\b0 tests?\b[^\n]{0,40}\b(?:passed|run|found|completed)\b|\b0 passing\b|"
    r"\b0 examples?,\s*0 failures?\b",
    re.IGNORECASE,
)
HTTP_ERROR = re.compile(r"\bHTTP/\d\.\d\s+5\d\d\b|\bstatus(?: code)?[:=]?\s*5\d\d\b", re.IGNORECASE)
ERROR_MARKER = re.compile(
    r"Traceback \(most recent call last\)|^\s*panic:|\bSegmentation fault\b|"
    r"^\s*(?:ERROR|FATAL)\b|\bfatal error\b|\bUnhandled exception\b",
    re.IGNORECASE | re.MULTILINE,
)
TRUNCATED = re.compile(r"\[truncated\]|\[\d+ (?:chars?|bytes?) omitted\]|output truncated", re.IGNORECASE)

TIMEOUT_EXIT_CODE = 124

_MODEL: Any = None
_MODEL_PATH: str | None = None


@dataclass
class Classification:
    label: str
    confidence: float
    probabilities: dict[str, float]
    advisory: bool
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _model() -> Any:
    global _MODEL, _MODEL_PATH
    path = os.environ.get("PROOF_MCP_WEIGHTS") or None
    if _MODEL is None or path != _MODEL_PATH:
        from verdict_tiny import Verdict

        _MODEL = Verdict(path)
        _MODEL_PATH = path
    return _MODEL


def detect_reasons(
    command: str,
    exit_code: int | None,
    stdout: str,
    stderr: str,
    timed_out: bool = False,
) -> list[str]:
    """Deterministic, explainable signals about what the command really did."""
    reasons: list[str] = []
    combined = f"{stdout or ''}\n{stderr or ''}"
    if timed_out:
        reasons.append("command timed out")
    elif exit_code is not None and exit_code != 0:
        reasons.append(f"non-zero exit code {exit_code}")
    if ZERO_TESTS.search(combined):
        reasons.append("zero tests ran")
    if not combined.strip():
        reasons.append("command produced no output")
    if HTTP_ERROR.search(combined):
        reasons.append("server error status in output")
    if ERROR_MARKER.search(stderr or ""):
        reasons.append("error marker in stderr")
    if TRUNCATED.search(combined):
        reasons.append("output was truncated")
    return reasons


def classify(
    command: str,
    exit_code: int | None,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
) -> Classification:
    """Label the outcome and list the reasons. Fails closed when the model is missing."""
    reasons = detect_reasons(command, exit_code, stdout, stderr, timed_out)
    code = TIMEOUT_EXIT_CODE if exit_code is None else int(exit_code)
    try:
        prediction = _model().predict(command or "", code, stdout or "", stderr or "")
    except Exception as exc:  # the model is optional at runtime; proof must stay fail-closed
        return Classification("unknown", 0.0, {}, True, reasons + [f"classifier unavailable: {exc}"])
    return Classification(
        label=prediction["label"],
        confidence=prediction["confidence"],
        probabilities=prediction["probabilities"],
        advisory=True,
        reasons=reasons,
    )