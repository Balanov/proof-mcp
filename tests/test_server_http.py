import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from proof_mcp.http import make_http_server
from proof_mcp.server import ProofServer

PY = f'"{sys.executable}"'


class HttpServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = ProofServer(os.path.join(self.tmp.name, ".proof"))
        self.httpd = make_http_server(self.server, "127.0.0.1", 0)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def post(self, payload, token=None, path="/mcp", raw=None):
        data = raw if raw is not None else json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            status = exc.code
            exc.close()
            return status, body

    def get(self, method="GET"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/mcp", method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            return status

    def test_tools_list_over_http(self):
        status, body = self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["result"]["tools"]), 6)

    def test_stateless_tools_call(self):
        status, body = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "proof_run", "arguments": {"command": f'{PY} -c "print(1)"'},
        }})
        self.assertEqual(status, 200)
        payload = json.loads(body)["result"]["structuredContent"]
        self.assertTrue(payload["proven"])

    def test_initialize_over_http(self):
        status, body = self.post({"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": {
            "protocolVersion": "2026-07-28", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"},
        }})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["result"]["protocolVersion"], "2026-07-28")

    def test_notification_returns_202(self):
        status, body = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(status, 202)
        self.assertEqual(body, "")

    def test_invalid_json_returns_400(self):
        status, body = self.post(None, raw=b"{not json")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"]["code"], -32700)

    def test_get_and_delete_are_405(self):
        self.assertEqual(self.get("GET"), 405)
        self.assertEqual(self.get("DELETE"), 405)

    def test_unknown_path_is_404(self):
        status, _ = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, path="/other")
        self.assertEqual(status, 404)

    def test_token_is_required_when_configured(self):
        guarded = make_http_server(self.server, "127.0.0.1", 0, token="secret")
        self.addCleanup(guarded.server_close)
        self.addCleanup(guarded.shutdown)
        port = guarded.server_address[1]
        threading.Thread(target=guarded.serve_forever, daemon=True).start()

        def call(token):
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8"),
                headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.status
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()
                return status

        self.assertEqual(call(None), 401)
        self.assertEqual(call("wrong"), 401)
        self.assertEqual(call("secret"), 200)

    def test_non_loopback_without_token_is_refused(self):
        with self.assertRaises(ValueError):
            make_http_server(self.server, "0.0.0.0", 0, token=None)
        with self.assertRaises(ValueError):
            make_http_server(self.server, "0.0.0.0", 0, token="")


if __name__ == "__main__":
    unittest.main()