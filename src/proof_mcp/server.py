"""MCP server: JSON-RPC 2.0, transport-agnostic.

The server answers ``initialize`` for older clients and also works without it,
as the stateless 2026-07-28 revision requires. Tool errors are results with
``isError: true``; only protocol mistakes become JSON-RPC errors.
"""
from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from . import __version__
from .tools import TOOLS, call_tool

PROTOCOL_VERSIONS = ("2026-07-28", "2025-11-25", "2025-06-18")
SERVER_INFO = {"name": "proof-mcp", "version": __version__, "title": "proof-mcp"}
INSTRUCTIONS = (
    "Exit code 0 is not proof. Call proof_run before reporting that a task is done; "
    "proven is true only when every blocking gate passed. Use proof_check to test a claim "
    "against a stored run, proof_diff when output shrinks between runs, and proof_export "
    "to hand someone the evidence."
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class ProofServer:
    def __init__(self, store_root: str | None = None) -> None:
        self.store_root = store_root
        self.protocol_version = PROTOCOL_VERSIONS[0]

    def handle(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "a request must be a JSON-RPC object")
        if message.get("jsonrpc") != "2.0":
            return _error(message.get("id"), INVALID_REQUEST, "jsonrpc must be \"2.0\"")
        method = message.get("method")
        if not isinstance(method, str):
            return _error(message.get("id"), INVALID_REQUEST, "method is required")
        params = message.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(message.get("id"), INVALID_PARAMS, "params must be an object")
        if "id" not in message:
            return None  # a notification: nothing to answer
        request_id = message["id"]
        try:
            if method == "initialize":
                result = self._initialize(params)
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                result = self._tools_call(params)
            elif method == "ping":
                result = {}
            else:
                return _error(request_id, METHOD_NOT_FOUND, f"unknown method: {method}")
        except RpcError as exc:
            return _error(request_id, exc.code, exc.message)
        except Exception as exc:  # never let a bug look like a tool result
            return _error(request_id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        self.protocol_version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {
            "protocolVersion": self.protocol_version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        }

    def _tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or name not in {tool["name"] for tool in TOOLS}:
            raise RpcError(INVALID_PARAMS, f"unknown tool: {name}")
        payload, is_error = call_tool(name, params.get("arguments", {}), self.store_root)
        text = json.dumps(payload, ensure_ascii=False)
        result: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": is_error}
        if not is_error:
            result["structuredContent"] = payload
        return result


def serve_stdio(server: ProofServer, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
    """Newline-delimited JSON-RPC on stdin/stdout. Nothing else is written to stdout."""
    source = stdin or sys.stdin
    sink = stdout or sys.stdout
    for line in source:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            response: dict[str, Any] | None = _error(None, PARSE_ERROR, f"invalid JSON: {exc}")
        else:
            response = server.handle(message)
        if response is not None:
            sink.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            sink.flush()