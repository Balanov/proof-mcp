"""Semantic outcome classification with deterministic reasons.

The label comes from a deterministic rule when a tool's own output is
unambiguous, and from the Verdict model otherwise. A rule that finds something
wrong only vetoes "success": the model still decides between failure, blocked
and unknown. The reasons come from regular expressions, so every verdict can
be explained without a model in the loop. The classification is advisory: the
gates decide what is proven.
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any

ZERO_TESTS = re.compile(
    r"collected 0 items|no tests ran|no tests found|no tests were found|\bran 0 tests\b|tests run:\s*0\b|no test files|"
    r"\b0 tests?\b[^\n]{0,40}\b(?:passed|run|found|completed)\b|\b0 passing\b|"
    r"\b0 examples?,\s*0 failures?\b|\b0 tests?\b[^\n]{0,30}\bout of 0\b",
    re.IGNORECASE,
)
HTTP_ERROR = re.compile(
    r"\bHTTP/\d\.\d\s+5\d\d\b|\bstatus(?: code)?[\"']?\s*[:=]\s*[\"']?\s*5\d\d\b",
    re.IGNORECASE,
)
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
    source: str = "model"
    detail: str = ""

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


def _predict(command: str, code: int, stdout: str, stderr: str) -> dict[str, Any] | None:
    try:
        return _model().predict(command or "", code, stdout or "", stderr or "")
    except Exception:
        return None


def classify(
    command: str,
    exit_code: int | None,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
) -> Classification:
    """Label the outcome and list the reasons. Fails closed when the model is missing."""
    from .outcome import decide

    reasons = detect_reasons(command, exit_code, stdout, stderr, timed_out)
    rule = decide(command, exit_code, stdout, stderr, timed_out)
    code = TIMEOUT_EXIT_CODE if exit_code is None else int(exit_code)

    if rule is not None and not rule.is_negative:
        return Classification(rule.label, 1.0, {rule.label: 1.0}, True, reasons, rule.source, rule.detail)

    prediction = _predict(command, code, stdout, stderr)
    if rule is not None:
        if prediction is None or prediction["label"] == "success":
            detail = rule.detail if prediction is None else f"{rule.detail}; the model said success, the output contradicts it"
            return Classification(rule.label, 1.0, {rule.label: 1.0}, True, reasons, rule.source, detail)
        label = prediction["label"]
        return Classification(
            label,
            prediction["confidence"],
            prediction["probabilities"],
            True,
            reasons,
            f"model+{rule.source}",
            f"{rule.detail}; the model chose {label}",
        )

    if prediction is None:
        return Classification("unknown", 0.0, {}, True, reasons + ["classifier unavailable"], "unavailable", "the Verdict model could not be loaded")
    return Classification(
        label=prediction["label"],
        confidence=prediction["confidence"],
        probabilities=prediction["probabilities"],
        advisory=True,
        reasons=reasons,
        source="model",
        detail="the Verdict model classified the outcome",
    )