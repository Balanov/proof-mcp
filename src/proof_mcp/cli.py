"""Command line for proof-mcp.

Exit codes: 0 proven or clean, 1 not proven or problems found, 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _gates_from(path: str | None) -> Any:
    if not path:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _call(name: str, arguments: dict[str, Any], store: str | None) -> tuple[dict[str, Any], bool]:
    from .tools import call_tool

    return call_tool(name, arguments, store)


def _cmd_serve(args: argparse.Namespace) -> int:
    from .server import ProofServer, serve_stdio

    server = ProofServer(args.store or os.environ.get("PROOF_MCP_HOME"))
    if args.http:
        from .http import serve_http

        serve_http(server, args.host, args.port, args.token or os.environ.get("PROOF_MCP_TOKEN"))
    else:
        serve_stdio(server)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    argv = list(args.argv)
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not argv:
        print("proof-mcp run: a command is required, for example: proof-mcp run -- pytest -q", file=sys.stderr)
        return 2
    try:
        gates = _gates_from(args.gates)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"proof-mcp run: cannot read gates: {exc}", file=sys.stderr)
        return 2
    arguments: dict[str, Any] = {"argv": argv, "timeout_ms": args.timeout_ms, "shell": args.shell}
    if args.cwd:
        arguments["cwd"] = args.cwd
    if gates is not None:
        arguments["gates"] = gates
    payload, is_error = _call("proof_run", arguments, args.store)
    _emit(payload)
    return 2 if is_error else (0 if payload["proven"] else 1)


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        gates = _gates_from(args.gates)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"proof-mcp check: cannot read gates: {exc}", file=sys.stderr)
        return 2
    payload, is_error = _call("proof_check", {"run_id": args.run_id, "gates": gates}, args.store)
    _emit(payload)
    return 2 if is_error else (0 if payload["proven"] else 1)


def _cmd_verify(args: argparse.Namespace) -> int:
    payload, is_error = _call("proof_verify", {}, args.store)
    _emit(payload)
    return 2 if is_error else (0 if payload["ok"] else 1)


def _cmd_history(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"limit": args.limit}
    if args.contains:
        arguments["command_contains"] = args.contains
    payload, is_error = _call("proof_history", arguments, args.store)
    _emit(payload)
    return 2 if is_error else 0


def _cmd_diff(args: argparse.Namespace) -> int:
    arguments: dict[str, Any] = {"run_id": args.run_id}
    if args.against:
        arguments["against"] = args.against
    payload, is_error = _call("proof_diff", arguments, args.store)
    _emit(payload)
    return 2 if is_error else 0


def _cmd_export(args: argparse.Namespace) -> int:
    payload, is_error = _call("proof_export", {"run_id": args.run_id, "redact": not args.raw}, args.store)
    _emit(payload)
    return 2 if is_error else 0


def _cmd_bench(args: argparse.Namespace) -> int:
    from .bench import format_summary, run_benchmark

    try:
        result = run_benchmark(args.out)
        if args.real:
            from .bench_real import format_real_summary, run_real_benchmark

            real = run_real_benchmark(args.out)
            result["real"] = real
            if args.out:
                from pathlib import Path

                Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except FileNotFoundError as exc:
        print(f"proof-mcp bench: {exc}", file=sys.stderr)
        return 2
    print(format_summary(result))
    passed = result["thresholds_passed"]
    if args.real:
        print()
        print(format_real_summary(result["real"]))
        passed = passed and result["real"]["thresholds_passed"]
    return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="proof-mcp", description="Exit code 0 is not proof.")
    parser.add_argument("--version", action="version", version=f"proof-mcp {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the MCP server")
    serve.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--token", help="bearer token; required outside loopback")
    serve.add_argument("--store")
    serve.set_defaults(func=_cmd_serve)

    run = sub.add_parser("run", help="run a command and prove the outcome")
    run.add_argument("argv", nargs=argparse.REMAINDER, help="the command, after --")
    run.add_argument("--cwd")
    run.add_argument("--timeout-ms", type=int, default=120_000)
    run.add_argument("--shell", action="store_true")
    run.add_argument("--gates", help="JSON file with an array of gates")
    run.add_argument("--store")
    run.set_defaults(func=_cmd_run)

    check = sub.add_parser("check", help="check a stored run against gates")
    check.add_argument("run_id")
    check.add_argument("--gates", required=True)
    check.add_argument("--store")
    check.set_defaults(func=_cmd_check)

    verify = sub.add_parser("verify", help="verify the evidence chain")
    verify.add_argument("--store")
    verify.set_defaults(func=_cmd_verify)

    history = sub.add_parser("history", help="list recent runs")
    history.add_argument("--limit", type=int, default=20)
    history.add_argument("--contains")
    history.add_argument("--store")
    history.set_defaults(func=_cmd_history)

    diff = sub.add_parser("diff", help="compare two runs")
    diff.add_argument("run_id")
    diff.add_argument("--against")
    diff.add_argument("--store")
    diff.set_defaults(func=_cmd_diff)

    export = sub.add_parser("export", help="export an evidence bundle")
    export.add_argument("run_id")
    export.add_argument("--raw", action="store_true", help="do not redact secrets")
    export.add_argument("--store")
    export.set_defaults(func=_cmd_export)

    bench = sub.add_parser("bench", help="run the reproducible benchmark")
    bench.add_argument("--out", help="write the results as JSON")
    bench.add_argument("--real", action="store_true", help="also run the real-tool benchmark (Python, Node, Go, HTTP)")
    bench.set_defaults(func=_cmd_bench)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130