import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

from proof_mcp.cli import main

PY = sys.executable


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = os.path.join(self.tmp.name, ".proof")

    def run_cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(argv)
        text = out.getvalue()
        return code, (json.loads(text) if text.strip() else None)

    def test_run_proves_a_clean_command(self):
        code, payload = self.run_cli(["run", "--store", self.store, "--", PY, "-c", "print('collected 3 items')"])
        self.assertEqual(code, 0)
        self.assertTrue(payload["proven"])
        self.assertEqual(payload["exit_code"], 0)

    def test_run_without_output_is_not_proven(self):
        code, payload = self.run_cli(["run", "--store", self.store, "--", PY, "-c", "pass"])
        self.assertEqual(code, 1)
        self.assertFalse(payload["proven"])
        self.assertIn("command produced no output", payload["verdict"]["reasons"])

    def test_run_requires_a_command(self):
        code, _ = self.run_cli(["run", "--store", self.store])
        self.assertEqual(code, 2)

    def test_run_with_gates_file(self):
        gates_path = os.path.join(self.tmp.name, "gates.json")
        with open(gates_path, "w", encoding="utf-8") as handle:
            json.dump([{"id": "has-text", "kind": "output_contains", "params": {"value": "hello"}}], handle)
        code, payload = self.run_cli(["run", "--store", self.store, "--gates", gates_path, "--", PY, "-c", "print('hello')"])
        self.assertEqual(code, 0)
        self.assertEqual([gate["id"] for gate in payload["gates"]], ["has-text"])

    def test_verify_empty_store_is_clean(self):
        code, payload = self.run_cli(["verify", "--store", self.store])
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])

    def test_history_and_export_and_check(self):
        _, run = self.run_cli(["run", "--store", self.store, "--", PY, "-c", "print('x')"])
        code, history = self.run_cli(["history", "--store", self.store])
        self.assertEqual(code, 0)
        self.assertEqual(history["runs"][0]["run_id"], run["run_id"])

        gates_path = os.path.join(self.tmp.name, "gates.json")
        with open(gates_path, "w", encoding="utf-8") as handle:
            json.dump([{"id": "not-empty", "kind": "output_not_empty"}], handle)
        code, check = self.run_cli(["check", run["run_id"], "--store", self.store, "--gates", gates_path])
        self.assertEqual(code, 0)
        self.assertTrue(check["proven"])

        code, bundle = self.run_cli(["export", run["run_id"], "--store", self.store])
        self.assertEqual(code, 0)
        self.assertEqual(bundle["type"], "proof-mcp-bundle")

        code, verify = self.run_cli(["verify", "--store", self.store])
        self.assertEqual(code, 0)
        self.assertTrue(verify["ok"])

    def test_check_with_unknown_run_is_bad_input(self):
        gates_path = os.path.join(self.tmp.name, "gates.json")
        with open(gates_path, "w", encoding="utf-8") as handle:
            json.dump([{"id": "g", "kind": "output_not_empty"}], handle)
        code, payload = self.run_cli(["check", "20260101T000000Z-deadbeef", "--store", self.store, "--gates", gates_path])
        self.assertEqual(code, 2)
        self.assertIn("error", payload)


if __name__ == "__main__":
    unittest.main()