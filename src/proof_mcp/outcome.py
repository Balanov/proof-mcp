"""Deterministic outcome rules for the tools people actually run.

The Verdict model is a good general classifier, but it was trained on
synthetic templates: it calls a Maven build with twelve passing tests
"unknown" and a JSON body with status 503 "success". These rules run first.

A rule that finds something wrong never guesses between failure, blocked and
unknown: the model makes that call and the rule only vetoes "success". A rule
that finds an unambiguous success, or that nothing ran at all, answers directly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .classify import ERROR_MARKER, HTTP_ERROR, TRUNCATED, ZERO_TESTS
from .gates import count_tests, looks_like_test_command

MISMATCH = re.compile(
    r"\bexpected\b\s*[:=]?\s*[\"']?([^\s,;)\"']+)[\"']?[^\n]{0,40}?\bgot\b\s*[:=]?\s*[\"']?([^\s,;)\"']+)",
    re.IGNORECASE,
)
NOTHING_RAN = re.compile(
    r"\bNO-SOURCE\b|no source files|nothing to (?:do|test|build|run)",
    re.IGNORECASE,
)
BLOCKER = re.compile(
    r"permission[ _]denied|access is denied|forbidden|unauthorized|authentication failed|quota exceeded|"
    r"command not found|not recognized as an internal or external command|no such file or directory|"
    r"cannot find the path|unable to load the service index|could not be resolved|could not resolve|"
    r"connection (?:refused|reset)|network is unreachable|network request failed|could not connect|"
    r"currently offline|not cached|address already in use|no space left|out of memory|"
    r"is missing|not installed|undefined function|module not found|no module named|"
    r"service unavailable|too many requests|rate limit|timed out|timeout",
    re.IGNORECASE,
)
FAILED_COUNT = re.compile(r"\b([1-9]\d*)\s+(?:failed|failures?|errors?|problems?)\b", re.IGNORECASE)
FAILED_FIELD = re.compile(r"\b(?:failures?|errors?|failed)\s*:\s*([1-9]\d*)\b", re.IGNORECASE)
FAILED_WORD = re.compile(
    r"^\s*FAIL\b(?!\w)|^\s*--- FAIL:|^\s*FAILURE:|\bFAILED\s*\(|\bTest Run Failed\b|\bBUILD FAILED\b|\bBUILD FAILURE\b|"
    r"^\s*[ℹi]\s+fail\s+[1-9]\d*\b|^\s*[✖✗]\s+\S|^\s*not ok\s+\d+\b",
    re.IGNORECASE | re.MULTILINE,
)
SUCCESS_PHRASE = re.compile(
    r"\bBUILD SUCCESS(?:FUL)?\b|\bNo problems found\b|\bAll (?:checks|tests) passed\b|"
    r"\b\d+\s+(?:files?|targets?|packages?|services?|modules?)\s+(?:were\s+)?(?:built|deployed|compiled|installed|updated)\b",
    re.IGNORECASE,
)

NEGATIVE = ("failure", "blocked")


@dataclass(frozen=True)
class Outcome:
    label: str
    source: str
    detail: str

    @property
    def is_negative(self) -> bool:
        return self.label in NEGATIVE


def _norm(value: str) -> str:
    return value.strip().strip("\"'").rstrip(".").lower()


def _first_line(text: str) -> str:
    return next((item.strip() for item in text.splitlines() if item.strip()), text.strip())[:80]


def decide(
    command: str,
    exit_code: int | None,
    stdout: str,
    stderr: str,
    timed_out: bool = False,
) -> Outcome | None:
    """Return an outcome when the output is unambiguous, otherwise None."""
    combined = f"{stdout or ''}\n{stderr or ''}"
    if timed_out:
        return Outcome("blocked", "rules:timeout", "the command was killed after the timeout")

    count = count_tests(combined)
    if count == 0 or ZERO_TESTS.search(combined):
        return Outcome("unknown", "rules:zero-tests", "no test ran")
    if NOTHING_RAN.search(combined):
        return Outcome("unknown", "rules:nothing-ran", "the output says there was nothing to do")

    mismatch = MISMATCH.search(combined)
    if mismatch and _norm(mismatch.group(1)) != _norm(mismatch.group(2)):
        return Outcome(
            "failure",
            "rules:mismatch",
            f"the output reports a mismatch: expected {mismatch.group(1)}, got {mismatch.group(2)}",
        )

    http = HTTP_ERROR.search(combined)
    if http:
        return Outcome("failure", "rules:http-5xx", f"the output contains a server error status: {_first_line(http.group(0))}")

    marker = ERROR_MARKER.search(combined)
    if marker:
        label = "blocked" if BLOCKER.search(combined) else "failure"
        return Outcome(label, "rules:error-marker", f"the output contains an error marker: {_first_line(marker.group(0))}")

    if TRUNCATED.search(combined):
        return Outcome("unknown", "rules:truncated", "the output was truncated")

    failed = FAILED_COUNT.search(combined) or FAILED_FIELD.search(combined) or FAILED_WORD.search(combined)
    if failed:
        return Outcome("failure", "rules:failures-reported", f"the output reports failures: {_first_line(failed.group(0))}")

    if exit_code == 0 and looks_like_test_command(command) and count is not None and count > 0:
        return Outcome("success", "rules:tests-passed", f"{count} tests ran and the output reports no failures")

    phrase = SUCCESS_PHRASE.search(combined)
    if phrase and exit_code == 0:
        return Outcome("success", "rules:success-phrase", f"the output states success: {_first_line(phrase.group(0))}")

    return None