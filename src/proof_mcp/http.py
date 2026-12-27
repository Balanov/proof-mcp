"""Streamable HTTP transport: POST one JSON-RPC message, get one answer.

No sessions and no server-initiated streams: the 2026-07-28 revision removed
transport-level sessions and this server needs none. A bearer token is
required whenever the listener is not on the loopback interface, because
``proof_run`` executes commands.
"""
from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .server import ProofServer

MAX_BODY_BYTES = 4_000_000
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
PARSE_ERROR = -32700


def make_http_server(
    server: ProofServer,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str | None = None,
) -> ThreadingHTTPServer:
    if host not in LOOPBACK and not token:
        raise ValueError("a bearer token is required when listening outside the loopback interface")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "proof-mcp"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - signature is fixed by the base class
            return

        def _send(self, status: int, body: bytes = b"", content_type: str | None = None) -> None:
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _authorized(self) -> bool:
            if not token:
                return True
            header = self.headers.get("Authorization", "")
            return header.startswith("Bearer ") and hmac.compare_digest(header[7:], token)

        def do_POST(self) -> None:  # noqa: N802 - name is fixed by the base class
            if self.path.split("?")[0] not in ("/", "/mcp"):
                self._send(404, b'{"error":"not found"}', "application/json")
                return
            if not self._authorized():
                self._send(401, b'{"error":"unauthorized"}', "application/json")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_BODY_BYTES:
                self._send(413, b'{"error":"body missing or too large"}', "application/json")
                return
            try:
                message = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                body = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": f"invalid JSON: {exc}"}})
                self._send(400, body.encode("utf-8"), "application/json")
                return
            response = server.handle(message)
            if response is None:
                self._send(202)
                return
            self._send(200, json.dumps(response, ensure_ascii=False).encode("utf-8"), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            self._send(405, b'{"error":"this server does not open streams"}', "application/json")

        def do_DELETE(self) -> None:  # noqa: N802
            self._send(405, b'{"error":"this server has no sessions"}', "application/json")

    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd


def serve_http(server: ProofServer, host: str = "127.0.0.1", port: int = 8765, token: str | None = None) -> None:
    httpd = make_http_server(server, host, port, token)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()