"""The six proof tools: JSON Schemas and handlers.

A handler returns ``(payload, is_error)``. A tool that cannot do its job is a
result with ``isError: true``; only protocol mistakes become JSON-RPC errors.
"""
from __future__ import annotations

import os
from typing import Any, Callable

from .classify import classify
from .gates import HANDLERS, Gate, GateError, default_gates, evaluate_gates, proven
from .runner import DEFAULT_TIMEOUT_MS, RunError, RunResult, run_command
from .store import ProofStore, StoreError

PREVIEW_CHARS = 4000
MAX_TIMEOUT_MS = 600_000

GATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "A name for this gate, shown in the result."},
        "kind": {"type": "string", "enum": sorted(HANDLERS), "description": "What the gate checks."},
        "severity": {"type": "string", "enum": ["blocking", "advisory"], "default": "blocking"},
        "params": {"type": "object", "description": "Parameters for the kind, for example {\"value\": \"3 passed\"} for output_contains."},
    },
    "required": ["id", "kind"],
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "proof_run",
        "title": "Run a command and prove the outcome",
        "description": (
            "Run a command, classify what actually happened instead of trusting the exit code, "
            "check the acceptance gates, and store tamper-evident evidence. proven is true only "
            "when every blocking gate passed. Use it before telling anyone a task is done."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Command line, split into arguments without a shell."},
                "argv": {"type": "array", "items": {"type": "string"}, "description": "Exact argument vector; use this when a path contains spaces or backslashes."},
                "cwd": {"type": "string", "description": "Working directory. Defaults to the server's directory."},
                "shell": {"type": "boolean", "default": False, "description": "Run through the system shell. Off by default."},
                "timeout_ms": {"type": "integer", "default": DEFAULT_TIMEOUT_MS, "minimum": 1, "maximum": MAX_TIMEOUT_MS},
                "env": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Extra environment variables."},
                "gates": {"type": "array", "items": GATE_SCHEMA, "description": "Acceptance gates. Omit for the defaults: verdict success, exit code 0, output present, no error markers, and for test commands at least one test ran."},
                "store": {"type": "string", "description": "Proof store directory. Defaults to .proof in the working directory."},
            },
        },
    },
    {
        "name": "proof_check",
        "title": "Check a stored run against gates",
        "description": "Evaluate acceptance gates against a run that is already in the store, without running anything again. The re-check is recorded in the evidence chain.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "gates": {"type": "array", "items": GATE_SCHEMA},
                "store": {"type": "string"},
            },
            "required": ["run_id", "gates"],
        },
    },
    {
        "name": "proof_verify",
        "title": "Verify the evidence chain",
        "description": "Recompute the hash chain, check signatures when a key is configured, and confirm that every stored artifact is unchanged.",
        "inputSchema": {
            "type": "object",
            "properties": {"store": {"type": "string"}},
        },
    },
    {
        "name": "proof_history",
        "title": "List recent runs",
        "description": "List recent runs with their verdict and whether they were proven.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 1000},
                "command_contains": {"type": "string"},
                "store": {"type": "string"},
            },
        },
    },
    {
        "name": "proof_diff",
        "title": "Compare two runs",
        "description": "Compare a run with an earlier run of the same command. Flags output that shrank while the verdict stayed the same.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "against": {"type": "string", "description": "The earlier run. Defaults to the previous run of the same command."},
                "store": {"type": "string"},
            },
            "required": ["run_id"],
        },
    },
    {
        "name": "proof_export",
        "title": "Export an evidence bundle",
        "description": "Export a run as a shareable bundle: metadata, chain record and output. Secrets are redacted unless redact is false.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "redact": {"type": "boolean", "default": True},
                "store": {"type": "string"},
            },
            "required": ["run_id"],
        },
    },
]


def _key() -> str | None:
    return os.environ.get("PROOF_MCP_KEY") or None


def _store(args: dict[str, Any], default_root: str | None) -> ProofStore:
    return ProofStore(args.get("store") or default_root)


def _parse_gates(raw: Any) -> list[Gate]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise GateError("gates must be an array")
    return [Gate.from_dict(item) for item in raw]


def _receipt(record: dict[str, Any]) -> dict[str, Any]:
    return {"id": record["id"], "hash": record["hash"], "prev": record["prev"], "signed": "sig" in record}


def _verdict(classification: Any) -> dict[str, Any]:
    return {
        "label": classification.label,
        "confidence": classification.confidence,
        "reasons": classification.reasons,
        "source": classification.source,
        "detail": classification.detail,
        "advisory": True,
    }


def _run_payload(run: RunResult, classification: Any, results: list[Any], is_proven: bool, record: dict[str, Any], store: ProofStore) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "command": run.command,
        "cwd": run.cwd,
        "exit_code": run.exit_code,
        "timed_out": run.timed_out,
        "duration_ms": run.duration_ms,
        "verdict": _verdict(classification),
        "gates": [item.to_dict() for item in results],
        "proven": is_proven,
        "stdout_preview": run.stdout[:PREVIEW_CHARS],
        "stderr_preview": run.stderr[:PREVIEW_CHARS],
        "stdout_bytes": run.stdout_bytes,
        "stderr_bytes": run.stderr_bytes,
        "truncated": {"stdout": run.stdout_truncated, "stderr": run.stderr_truncated},
        "receipt": _receipt(record),
        "store": str(store.root),
    }


def _proof_run(args: dict[str, Any], default_root: str | None) -> tuple[dict[str, Any], bool]:
    command, argv = args.get("command"), args.get("argv")
    if not command and not argv:
        return {"error": "command or argv is required"}, True
    try:
        timeout_ms = int(args.get("timeout_ms", DEFAULT_TIMEOUT_MS))
    except (TypeError, ValueError):
        return {"error": "timeout_ms must be an integer"}, True
    if not 1 <= timeout_ms <= MAX_TIMEOUT_MS:
        return {"error": f"timeout_ms must be between 1 and {MAX_TIMEOUT_MS}"}, True
    try:
        gates = _parse_gates(args.get("gates"))
    except GateError as exc:
        return {"error": str(exc)}, True
    env = args.get("env")
    if env is not None and not isinstance(env, dict):
        return {"error": "env must be an object"}, True
    try:
        run = run_command(
            argv=argv if isinstance(argv, list) else None,
            command=command if isinstance(command, str) else None,
            cwd=args.get("cwd") or None,
            timeout_ms=timeout_ms,
            env=env,
            shell=bool(args.get("shell", False)),
        )
    except (RunError, ValueError) as exc:
        return {"error": str(exc)}, True
    classification = classify(run.command, run.exit_code, run.stdout, run.stderr, run.timed_out)
    results = evaluate_gates(gates or default_gates(run.command), run, classification, run.cwd)
    is_proven = proven(results)
    store = _store(args, default_root)
    try:
        record = store.save_run(run, classification, results, is_proven, key=_key())
    except StoreError as exc:
        return {"error": str(exc)}, True
    return _run_payload(run, classification, results, is_proven, record, store), False


def _proof_check(args: dict[str, Any], default_root: str | None) -> tuple[dict[str, Any], bool]:
    run_id = args.get("run_id")
    if not isinstance(run_id, str):
        return {"error": "run_id is required"}, True
    try:
        gates = _parse_gates(args.get("gates"))
    except GateError as exc:
        return {"error": str(exc)}, True
    if not gates:
        return {"error": "gates is required"}, True
    store = _store(args, default_root)
    try:
        run = store.load_result(run_id)
    except StoreError as exc:
        return {"error": str(exc)}, True
    classification = classify(run.command, run.exit_code, run.stdout, run.stderr, run.timed_out)
    results = evaluate_gates(gates, run, classification, run.cwd)
    is_proven = proven(results)
    record = store.append_check(run_id, results, is_proven, key=_key())
    return {
        "run_id": run_id,
        "verdict": _verdict(classification),
        "gates": [item.to_dict() for item in results],
        "proven": is_proven,
        "receipt": _receipt(record),
    }, False


def _proof_verify(args: dict[str, Any], default_root: str | None) -> tuple[dict[str, Any], bool]:
    store = _store(args, default_root)
    key = _key()
    try:
        ok, problems = store.verify(key=key)
        count = store.count_records()
    except StoreError as exc:
        return {"error": str(exc)}, True
    return {"ok": ok, "problems": problems, "records": count, "signed": bool(key)}, False


def _proof_history(args: dict[str, Any], default_root: str | None) -> tuple[dict[str, Any], bool]:
    store = _store(args, default_root)
    try:
        limit = max(1, min(1000, int(args.get("limit", 20))))
    except (TypeError, ValueError):
        return {"error": "limit must be an integer"}, True
    try:
        runs = store.list_runs(limit=limit, command_contains=args.get("command_contains"))
    except StoreError as exc:
        return {"error": str(exc)}, True
    return {"runs": runs}, False


def _proof_diff(args: dict[str, Any], default_root: str | None) -> tuple[dict[str, Any], bool]:
    run_id, against = args.get("run_id"), args.get("against")
    if not isinstance(run_id, str):
        return {"error": "run_id is required"}, True
    store = _store(args, default_root)
    try:
        current = store.load_result(run_id)
        current_meta = store.load_run(run_id)
        if not against:
            for item in store.list_runs(limit=10_000):
                if item["run_id"] != run_id and item["command"] == current.command:
                    against = item["run_id"]
                    break
        if not against:
            return {"error": "no earlier run with the same command; pass against"}, True
        previous = store.load_result(against)
        previous_meta = store.load_run(against)
    except StoreError as exc:
        return {"error": str(exc)}, True
    before, after = previous_meta["classification"]["label"], current_meta["classification"]["label"]
    return {
        "run_id": run_id,
        "against": against,
        "stdout_bytes": {"before": previous.stdout_bytes, "after": current.stdout_bytes, "delta": current.stdout_bytes - previous.stdout_bytes},
        "stderr_bytes": {"before": previous.stderr_bytes, "after": current.stderr_bytes, "delta": current.stderr_bytes - previous.stderr_bytes},
        "exit_code": {"before": previous.exit_code, "after": current.exit_code},
        "verdict": {"before": before, "after": after},
        "proven": {"before": previous_meta["proven"], "after": current_meta["proven"]},
        "stdout_identical": current.stdout == previous.stdout,
        "output_shrank_without_verdict_change": current.stdout_bytes * 2 < previous.stdout_bytes and before == after,
    }, False


def _proof_export(args: dict[str, Any], default_root: str | None) -> tuple[dict[str, Any], bool]:
    run_id = args.get("run_id")
    if not isinstance(run_id, str):
        return {"error": "run_id is required"}, True
    store = _store(args, default_root)
    try:
        return store.export(run_id, redact=bool(args.get("redact", True))), False
    except StoreError as exc:
        return {"error": str(exc)}, True


TOOL_HANDLERS: dict[str, Callable[[dict[str, Any], str | None], tuple[dict[str, Any], bool]]] = {
    "proof_run": _proof_run,
    "proof_check": _proof_check,
    "proof_verify": _proof_verify,
    "proof_history": _proof_history,
    "proof_diff": _proof_diff,
    "proof_export": _proof_export,
}


def call_tool(name: str, arguments: Any, store_root: str | None = None) -> tuple[dict[str, Any], bool]:
    handler = TOOL_HANDLERS.get(name)
    if handler is None:
        return {"error": f"unknown tool: {name}"}, True
    if not isinstance(arguments, dict):
        return {"error": "arguments must be an object"}, True
    return handler(arguments, store_root)