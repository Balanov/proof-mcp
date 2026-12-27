import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest


class Client:
    def __init__(self, env):
        self.tmp = tempfile.TemporaryDirectory()
        self.err = open(os.path.join(self.tmp.name, "stderr.log"), "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "proof_mcp", "serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err,
            text=True, encoding="utf-8", env={**os.environ, "PROOF_MCP_HOME": os.path.join(self.tmp.name, ".proof")},
        )
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method, params=None, request_id=1):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        try:
            line = self.lines.get(timeout=60)
        except queue.Empty:
            raise AssertionError(f"no response to {method}")
        return json.loads(line)

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
        try:
            self.proc.stdout.close()
            self.err.close()
        except Exception:
            pass


PY = f'"{sys.executable}"'


class StdioServerTests(unittest.TestCase):
    def setUp(self):
        self.client = Client(os.environ)
        self.addCleanup(self.client.tmp.cleanup)
        self.addCleanup(self.client.close)

    def test_initialize_negotiates_protocol(self):
        r = self.client.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        result = r["result"]
        self.assertEqual(result["serverInfo"]["name"], "proof-mcp")
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("tools", result["capabilities"])

    def test_initialize_falls_back_to_supported_version(self):
        r = self.client.rpc("initialize", {"protocolVersion": "1999-01-01", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        self.assertIn(r["result"]["protocolVersion"], ("2026-07-28", "2025-11-25", "2025-06-18"))

    def test_tools_list(self):
        tools = self.client.rpc("tools/list")["result"]["tools"]
        names = [tool["name"] for tool in tools]
        self.assertEqual(names, ["proof_run", "proof_check", "proof_verify", "proof_history", "proof_diff", "proof_export"])
        for tool in tools:
            self.assertIn("inputSchema", tool)
            self.assertTrue(tool["description"])

    def test_stateless_tools_call_without_initialize(self):
        r = self.client.rpc("tools/call", {"name": "proof_run", "arguments": {"command": f'{PY} -c "print(1)"'}})
        result = r["result"]
        self.assertFalse(result["isError"])
        payload = result["structuredContent"]
        self.assertEqual(payload["exit_code"], 0)
        self.assertTrue(payload["proven"])
        self.assertEqual(payload["verdict"]["label"], "success")
        self.assertEqual(payload["receipt"]["prev"], "0" * 64)
        self.assertIn("1", payload["stdout_preview"])

    def test_green_but_broken_is_not_proven(self):
        code = "print('Ran 0 tests in 0.000s\\n\\nOK')"
        r = self.client.rpc("tools/call", {"name": "proof_run", "arguments": {
            "command": f'{PY} -c "{code}"',
            "gates": [{"id": "tests", "kind": "tests_ran", "params": {"min": 1}}],
        }})
        payload = r["result"]["structuredContent"]
        self.assertFalse(payload["proven"])
        self.assertIn("zero tests ran", payload["verdict"]["reasons"])
        failed = [gate for gate in payload["gates"] if gate["kind"] == "tests_ran" and not gate["passed"]]
        self.assertEqual(len(failed), 1)

    def test_unknown_method_and_tool(self):
        self.assertEqual(self.client.rpc("nope")["error"]["code"], -32601)
        self.assertEqual(self.client.rpc("tools/call", {"name": "nope", "arguments": {}})["error"]["code"], -32602)

    def test_tool_error_is_result_not_rpc_error(self):
        r = self.client.rpc("tools/call", {"name": "proof_run", "arguments": {}})
        self.assertNotIn("error", r)
        self.assertTrue(r["result"]["isError"])
        self.assertIn("error", json.loads(r["result"]["content"][0]["text"]))

    def test_notification_gets_no_response(self):
        self.client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        r = self.client.rpc("ping")
        self.assertEqual(r["result"], {})
        self.assertEqual(r["id"], 1)

    def test_invalid_json_line(self):
        self.client.proc.stdin.write("not json\n")
        self.client.proc.stdin.flush()
        r = json.loads(self.client.lines.get(timeout=30))
        self.assertEqual(r["error"]["code"], -32700)
        self.assertIsNone(r["id"])

    def test_check_verify_history_export_and_diff(self):
        first = self.client.rpc("tools/call", {"name": "proof_run", "arguments": {"command": f'{PY} -c "print(\'collected 3 items\')"'}})["result"]["structuredContent"]
        second = self.client.rpc("tools/call", {"name": "proof_run", "arguments": {"command": f'{PY} -c "print(\'collected 3 items\')"'}})["result"]["structuredContent"]
        self.assertNotEqual(first["run_id"], second["run_id"])

        check = self.client.rpc("tools/call", {"name": "proof_check", "arguments": {
            "run_id": first["run_id"],
            "gates": [{"id": "has-items", "kind": "output_contains", "params": {"value": "collected 3 items"}}],
        }})["result"]["structuredContent"]
        self.assertTrue(check["proven"])

        verify = self.client.rpc("tools/call", {"name": "proof_verify", "arguments": {}})["result"]["structuredContent"]
        self.assertTrue(verify["ok"], verify["problems"])
        self.assertEqual(verify["records"], 3)

        history = self.client.rpc("tools/call", {"name": "proof_history", "arguments": {"limit": 10}})["result"]["structuredContent"]
        self.assertEqual(len(history["runs"]), 2)

        diff = self.client.rpc("tools/call", {"name": "proof_diff", "arguments": {"run_id": second["run_id"]}})["result"]["structuredContent"]
        self.assertEqual(diff["against"], first["run_id"])
        self.assertTrue(diff["stdout_identical"])
        self.assertFalse(diff["output_shrank_without_verdict_change"])

        export = self.client.rpc("tools/call", {"name": "proof_export", "arguments": {"run_id": first["run_id"]}})["result"]["structuredContent"]
        self.assertEqual(export["type"], "proof-mcp-bundle")
        self.assertEqual(export["record"]["body"]["run_id"], first["run_id"])

    def test_check_requires_gates_and_known_run(self):
        no_gates = self.client.rpc("tools/call", {"name": "proof_check", "arguments": {"run_id": "x"}})["result"]
        self.assertTrue(no_gates["isError"])
        unknown = self.client.rpc("tools/call", {"name": "proof_check", "arguments": {
            "run_id": "20260101T000000Z-deadbeef", "gates": [{"id": "g", "kind": "output_not_empty"}],
        }})["result"]
        self.assertTrue(unknown["isError"])


if __name__ == "__main__":
    unittest.main()