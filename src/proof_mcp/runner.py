"""Run a command and capture what actually happened.

The runner never uses a shell unless the caller asks for one explicitly, never
gives the child stdin, and bounds what it keeps in memory so a runaway command
cannot exhaust the server.
"""
from __future__ import annotations

import os
import shlex
import signal
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

DEFAULT_TIMEOUT_MS = 120_000
MAX_STREAM_BYTES = 2_000_000
HEAD_BYTES = 262_144
TAIL_BYTES = 262_144


class RunError(RuntimeError):
    """The command could not be started."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]


@dataclass
class RunResult:
    run_id: str
    argv: list[str]
    cwd: str
    exit_code: int | None
    timed_out: bool
    duration_ms: int
    stdout: str
    stderr: str
    stdout_bytes: int
    stderr_bytes: int
    stdout_truncated: bool
    stderr_truncated: bool
    started_at: str
    finished_at: str
    shell: bool = False

    @property
    def command(self) -> str:
        if self.shell:
            return " ".join(self.argv)
        return shlex.join(self.argv)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bound(text: str) -> tuple[str, int, bool]:
    size = len(text.encode("utf-8", "replace"))
    if size <= MAX_STREAM_BYTES:
        return text, size, False
    omitted = size - HEAD_BYTES - TAIL_BYTES
    return f"{text[:HEAD_BYTES]}\n[proof-mcp: {omitted} bytes omitted]\n{text[-TAIL_BYTES:]}", size, True


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def run_command(
    argv: Sequence[str] | None = None,
    cwd: str | Path | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    env: dict[str, str] | None = None,
    shell: bool = False,
    command: str | None = None,
    run_id: str | None = None,
) -> RunResult:
    """Execute one command and return everything the proof layer needs.

    ``argv`` is the exact argument vector. ``command`` is a convenience string
    split with POSIX rules; on Windows, pass ``argv`` when a path contains
    backslashes. ``shell=True`` hands the string to the system shell and is
    never the default.
    """
    if argv is None and command is None:
        raise ValueError("argv or command is required")
    if argv is None:
        argv = shlex.split(command or "", posix=True)
    if isinstance(argv, (str, bytes)) or not all(isinstance(item, str) for item in argv):
        raise ValueError("argv must be a list of strings")
    argv = list(argv)
    if not argv:
        raise ValueError("argv must not be empty")

    child_env = dict(os.environ)
    if env:
        child_env.update({str(key): str(value) for key, value in env.items()})
    workdir = str(Path(cwd).resolve()) if cwd else os.getcwd()
    if not Path(workdir).is_dir():
        raise RunError(f"cwd does not exist: {workdir}")

    args: list[str] | str = argv
    if shell:
        args = command if command is not None else shlex.join(argv)
    popen_extra: dict[str, Any] = {"shell": True} if shell else {}
    if os.name == "nt":
        popen_extra["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_extra["start_new_session"] = True

    started_at = _now()
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            args,
            cwd=workdir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_env,
            text=True,
            encoding="utf-8",
            errors="replace",
            **popen_extra,
        )
    except (OSError, ValueError) as exc:
        raise RunError(f"cannot start command: {exc}") from exc

    timed_out = False
    try:
        out, err = proc.communicate(timeout=max(0.001, timeout_ms / 1000))
        exit_code: int | None = proc.returncode
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        exit_code, timed_out = None, True
    duration_ms = int((time.monotonic() - started) * 1000)

    stdout, stdout_bytes, stdout_truncated = _bound(out or "")
    stderr, stderr_bytes, stderr_truncated = _bound(err or "")
    return RunResult(
        run_id=run_id or new_run_id(),
        argv=argv,
        cwd=workdir,
        exit_code=exit_code,
        timed_out=timed_out,
        duration_ms=duration_ms,
        stdout=stdout,
        stderr=stderr,
        stdout_bytes=stdout_bytes,
        stderr_bytes=stderr_bytes,
        stdout_truncated=stdout_truncated,
        stderr_truncated=stderr_truncated,
        started_at=started_at,
        finished_at=_now(),
        shell=shell,
    )