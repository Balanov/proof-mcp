import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from proof_mcp.classify import classify
from proof_mcp.gates import default_gates, evaluate_gates
from proof_mcp.runner import RunResult
from proof_mcp.store import ProofStore, StoreError


def make_run(**overrides) -> RunResult:
    base = dict(
        run_id="20260101T000000Z-aaaaaaaa", argv=["pytest", "-q"], cwd=".", exit_code=0, timed_out=False,
        duration_ms=12, stdout="collected 3 items\n3 passed", stderr="", stdout_bytes=27, stderr_bytes=0,
        stdout_truncated=False, stderr_truncated=False, started_at="t0", finished_at="t1", shell=False,
    )
    base.update(overrides)
    return RunResult(**base)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ProofStore(Path(self.tmp.name) / ".proof")
        self.run = make_run()
        self.cls = classify("pytest -q", 0, self.run.stdout, "")
        self.results = evaluate_gates(default_gates("pytest -q"), self.run, self.cls, ".")

    def save(self, run=None, key=None):
        run = run or self.run
        return self.store.save_run(run, self.cls, self.results, True, key=key)

    def test_save_and_load(self):
        record = self.save()
        self.assertEqual(record["prev"], "0" * 64)
        meta = self.store.load_run(self.run.run_id)
        self.assertTrue(meta["proven"])
        self.assertEqual(meta["classification"]["label"], self.cls.label)
        self.assertEqual(self.store.read_stream(self.run.run_id, "stdout"), self.run.stdout)
        self.assertEqual(self.store.read_stream(self.run.run_id, "stderr"), "")

    def test_meta_has_no_streams(self):
        self.save()
        self.assertNotIn("stdout", self.store.load_run(self.run.run_id)["run"])

    def test_chain_links_runs(self):
        first = self.save()
        second = self.save(replace(self.run, run_id="20260101T000001Z-bbbbbbbb"))
        self.assertEqual(second["prev"], first["hash"])
        self.assertEqual(second["id"], "p000002")

    def test_verify_ok(self):
        self.save()
        ok, problems = self.store.verify()
        self.assertTrue(ok, problems)
        self.assertEqual(problems, [])

    def test_verify_detects_altered_artifact(self):
        self.save()
        path = self.store.runs_dir / self.run.run_id / "stdout.txt"
        path.write_text("2 passed", encoding="utf-8")
        ok, problems = self.store.verify()
        self.assertFalse(ok)
        self.assertTrue(any("stdout" in p for p in problems), problems)

    def test_verify_detects_altered_record(self):
        record = self.save()
        record["body"]["proven"] = False
        import json
        self.store.chain_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
        ok, problems = self.store.verify()
        self.assertFalse(ok)
        self.assertTrue(any("hash mismatch" in p for p in problems), problems)

    def test_verify_detects_removed_record(self):
        self.save()
        self.save(replace(self.run, run_id="20260101T000001Z-bbbbbbbb"))
        lines = self.store.chain_path.read_text(encoding="utf-8").splitlines()
        self.store.chain_path.write_text(lines[1] + "\n", encoding="utf-8")
        ok, problems = self.store.verify()
        self.assertFalse(ok)
        self.assertTrue(any("chain broken" in p for p in problems), problems)

    def test_signature_requires_key(self):
        self.save(key="secret")
        self.assertTrue(self.store.verify(key="secret")[0])
        self.assertFalse(self.store.verify(key="wrong")[0])
        self.assertFalse(self.store.verify()[0])

    def test_duplicate_run_id_is_rejected(self):
        self.save()
        with self.assertRaises(StoreError):
            self.save()

    def test_invalid_run_id_is_rejected(self):
        for bad in ("../../etc", "a/b", "", ".hidden"):
            with self.assertRaises(StoreError):
                self.store.load_run(bad)

    def test_list_runs_filters_by_command(self):
        self.save()
        other = replace(self.run, run_id="20260101T000001Z-bbbbbbbb", argv=["npm", "run", "build"])
        self.store.save_run(other, self.cls, self.results, True)
        self.assertEqual(len(self.store.list_runs()), 2)
        only_pytest = self.store.list_runs(command_contains="pytest")
        self.assertEqual([item["run_id"] for item in only_pytest], [self.run.run_id])

    def test_export_redacts_secrets_by_default(self):
        leaked = make_run(stdout="token ghp_abcdefghijklmnopqrstuvwxyz0123")
        self.store.save_run(leaked, self.cls, self.results, True)
        bundle = self.store.export(leaked.run_id)
        self.assertNotIn("ghp_", bundle["stdout"])
        self.assertTrue(bundle["redacted"])
        self.assertIn("ghp_", self.store.export(leaked.run_id, redact=False)["stdout"])

    def test_load_result_round_trip(self):
        self.save()
        result = self.store.load_result(self.run.run_id)
        self.assertEqual(result.stdout, self.run.stdout)
        self.assertEqual(result.exit_code, 0)


if __name__ == "__main__":
    unittest.main()