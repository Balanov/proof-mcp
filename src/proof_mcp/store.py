"""The proof store: what was run, what came out, and a tamper-evident chain.

Layout (``.proof/`` in the working directory, or ``$PROOF_MCP_HOME``)::

    runs/<run_id>/meta.json    the run summary, the verdict, the gate results
    runs/<run_id>/stdout.txt   the captured streams, as they happened
    runs/<run_id>/stderr.txt
    chain.jsonl                one hash-chained record per run

The chain uses the primitives from ``mcp-attest``: each record commits to the
previous one, so removing, reordering or editing a record breaks the chain.
With a key, every record is also signed with HMAC-SHA256.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from typing import Any

from .classify import Classification
from .gates import GateResult
from .runner import RunResult

CHAIN_FILE = "chain.jsonl"
RUNS_DIR = "runs"
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
STREAMS = ("stdout", "stderr")


class StoreError(RuntimeError):
    """The store is missing data, or the request is not valid."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _run_summary(run: RunResult) -> dict[str, Any]:
    summary = run.to_dict()
    summary.pop("stdout", None)
    summary.pop("stderr", None)
    return summary


class ProofStore:
    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            root = os.environ.get("PROOF_MCP_HOME") or ".proof"
        self.root = Path(root)
        self.runs_dir = self.root / RUNS_DIR
        self.chain_path = self.root / CHAIN_FILE

    # -- helpers ----------------------------------------------------------

    def _run_dir(self, run_id: Any) -> Path:
        if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id):
            raise StoreError(f"invalid run id: {run_id!r}")
        return self.runs_dir / run_id

    def _read_chain(self) -> list[dict[str, Any]]:
        if not self.chain_path.exists():
            return []
        records: list[dict[str, Any]] = []
        with open(self.chain_path, encoding="utf-8") as handle:
            for number, line in enumerate(handle, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise StoreError(f"chain line {number} is not JSON: {exc}") from exc
        return records

    # -- writing ----------------------------------------------------------

    def save_run(
        self,
        run: RunResult,
        classification: Classification,
        results: list[GateResult],
        is_proven: bool,
        key: str | None = None,
    ) -> dict[str, Any]:
        from mcp_attest.receipts import GENESIS, chain_hash, sign

        run_dir = self._run_dir(run.run_id)
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise StoreError(f"run {run.run_id} is already stored") from exc
        _write_text(run_dir / "stdout.txt", run.stdout)
        _write_text(run_dir / "stderr.txt", run.stderr)
        meta = {
            "run": _run_summary(run),
            "classification": classification.to_dict(),
            "gates": [item.to_dict() for item in results],
            "proven": is_proven,
        }
        _write_text(run_dir / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

        body = {
            "run_id": run.run_id,
            "ts": run.finished_at,
            "argv": run.argv,
            "cwd": run.cwd,
            "exit_code": run.exit_code,
            "timed_out": run.timed_out,
            "duration_ms": run.duration_ms,
            "stdout_sha256": _sha256_file(run_dir / "stdout.txt"),
            "stderr_sha256": _sha256_file(run_dir / "stderr.txt"),
            "verdict": classification.label,
            "confidence": classification.confidence,
            "reasons": classification.reasons,
            "gates": [
                {"id": item.id, "kind": item.kind, "severity": item.severity, "passed": item.passed}
                for item in results
            ],
            "proven": is_proven,
        }
        records = self._read_chain()
        prev = str(records[-1].get("hash")) if records else GENESIS
        digest = chain_hash(prev, body)
        record: dict[str, Any] = {
            "type": "proof",
            "id": f"p{len(records) + 1:06d}",
            "prev": prev,
            "body": body,
            "hash": digest,
        }
        signature = sign(digest, key)
        if signature:
            record["sig"] = signature
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.chain_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        return record

    # -- reading ----------------------------------------------------------

    def load_run(self, run_id: str) -> dict[str, Any]:
        path = self._run_dir(run_id) / "meta.json"
        if not path.is_file():
            raise StoreError(f"run {run_id} is not in the store")
        return json.loads(path.read_text(encoding="utf-8"))

    def read_stream(self, run_id: str, stream: str) -> str:
        if stream not in STREAMS:
            raise StoreError(f"unknown stream {stream!r}")
        path = self._run_dir(run_id) / f"{stream}.txt"
        if not path.is_file():
            raise StoreError(f"run {run_id} has no {stream}")
        return path.read_text(encoding="utf-8")

    def load_result(self, run_id: str) -> RunResult:
        meta = self.load_run(run_id)
        summary = dict(meta["run"])
        summary["stdout"] = self.read_stream(run_id, "stdout")
        summary["stderr"] = self.read_stream(run_id, "stderr")
        return RunResult(**summary)

    def list_runs(self, limit: int = 20, command_contains: str | None = None) -> list[dict[str, Any]]:
        import shlex

        records = self._read_chain()
        items: list[dict[str, Any]] = []
        for record in reversed(records):
            body = record.get("body")
            if record.get("type") != "proof" or not isinstance(body, dict):
                continue
            command = shlex.join(body.get("argv") or [])
            if command_contains and command_contains.lower() not in command.lower():
                continue
            items.append({
                "run_id": body.get("run_id"),
                "ts": body.get("ts"),
                "command": command,
                "exit_code": body.get("exit_code"),
                "verdict": body.get("verdict"),
                "proven": body.get("proven"),
                "duration_ms": body.get("duration_ms"),
            })
            if len(items) >= max(0, int(limit)):
                break
        return items

    def count_records(self) -> int:
        return len(self._read_chain())

    def append_check(
        self,
        run_id: str,
        results: list[GateResult],
        is_proven: bool,
        key: str | None = None,
    ) -> dict[str, Any]:
        """Record a re-check of a stored run as a new link in the chain."""
        from datetime import datetime, timezone

        from mcp_attest.receipts import GENESIS, chain_hash, sign

        self.load_run(run_id)
        body = {
            "kind": "check",
            "run_id": run_id,
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "gates": [
                {"id": item.id, "kind": item.kind, "severity": item.severity, "passed": item.passed}
                for item in results
            ],
            "proven": is_proven,
        }
        records = self._read_chain()
        prev = str(records[-1].get("hash")) if records else GENESIS
        digest = chain_hash(prev, body)
        record: dict[str, Any] = {
            "type": "check",
            "id": f"p{len(records) + 1:06d}",
            "prev": prev,
            "body": body,
            "hash": digest,
        }
        signature = sign(digest, key)
        if signature:
            record["sig"] = signature
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.chain_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        return record

    def find_record(self, run_id: str) -> dict[str, Any] | None:
        for record in reversed(self._read_chain()):
            if record.get("type") == "proof" and isinstance(record.get("body"), dict) and record["body"].get("run_id") == run_id:
                return record
        return None

    # -- verification -----------------------------------------------------

    def verify(self, key: str | None = None, check_artifacts: bool = True) -> tuple[bool, list[str]]:
        from mcp_attest.receipts import GENESIS, chain_hash, sign

        try:
            records = self._read_chain()
        except StoreError as exc:
            return False, [str(exc)]
        problems: list[str] = []
        prev = GENESIS
        for index, record in enumerate(records):
            rid = str(record.get("id", f"#{index + 1}"))
            body = record.get("body")
            if not isinstance(body, dict):
                problems.append(f"{rid}: the record has no body")
                prev = str(record.get("hash", prev))
                continue
            if record.get("prev") != prev:
                problems.append(f"{rid}: chain broken, expected prev {prev[:12]}…")
            expected = chain_hash(prev, body)
            if record.get("hash") != expected:
                problems.append(f"{rid}: hash mismatch, the record was altered")
            signature = record.get("sig")
            if key:
                if not signature:
                    problems.append(f"{rid}: unsigned record in a signed chain")
                elif not hmac.compare_digest(sign(expected, key), str(signature)):
                    problems.append(f"{rid}: signature does not verify")
            elif signature:
                problems.append(f"{rid}: the record is signed but no key was given to verify it")
            if check_artifacts and "stdout_sha256" in body:
                run_id = body.get("run_id")
                for stream in STREAMS:
                    path = self.runs_dir / str(run_id) / f"{stream}.txt"
                    if not path.is_file():
                        problems.append(f"{rid}: {stream} artifact is missing")
                        continue
                    if _sha256_file(path) != body.get(f"{stream}_sha256"):
                        problems.append(f"{rid}: {stream} artifact was altered")
            prev = str(record.get("hash", expected))
        return (not problems), problems

    def export(self, run_id: str, redact: bool = True) -> dict[str, Any]:
        meta = self.load_run(run_id)
        record = self.find_record(run_id)
        if record is None:
            raise StoreError(f"run {run_id} has no chain record")
        stdout = self.read_stream(run_id, "stdout")
        stderr = self.read_stream(run_id, "stderr")
        if redact:
            from mcp_attest.evidence import redact as redact_text

            stdout, stderr = redact_text(stdout), redact_text(stderr)
        return {
            "type": "proof-mcp-bundle",
            "version": 1,
            "run_id": run_id,
            "redacted": redact,
            "meta": meta,
            "record": record,
            "stdout": stdout,
            "stderr": stderr,
        }