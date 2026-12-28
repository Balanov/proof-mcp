import unittest
from dataclasses import replace

from proof_mcp.classify import classify
from proof_mcp.gates import Gate, GateError, count_tests, default_gates, evaluate_gates, proven
from proof_mcp.runner import RunResult


def make_run(**overrides) -> RunResult:
    base = dict(
        run_id="r1", argv=["pytest"], cwd=".", exit_code=0, timed_out=False, duration_ms=10,
        stdout="collected 3 items\n3 passed in 0.01s", stderr="", stdout_bytes=40, stderr_bytes=0,
        stdout_truncated=False, stderr_truncated=False, started_at="t0", finished_at="t1", shell=False,
    )
    base.update(overrides)
    return RunResult(**base)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.run = make_run()
        self.cls = classify("pytest", 0, self.run.stdout, "")

    def test_default_gates_prove_a_passing_test_run(self):
        results = evaluate_gates(default_gates("pytest"), self.run, self.cls, ".")
        self.assertTrue(proven(results), [r.detail for r in results])

    def test_zero_tests_fails_the_tests_ran_gate(self):
        run = replace(self.run, stdout="Ran 0 tests in 0.000s\n\nOK", stdout_bytes=25)
        cls = classify("python -m unittest", 0, run.stdout, "")
        results = evaluate_gates(default_gates("python -m unittest"), run, cls, ".")
        self.assertFalse(proven(results))
        self.assertTrue(any(r.kind == "tests_ran" and not r.passed for r in results))

    def test_non_test_command_has_no_tests_ran_gate(self):
        self.assertNotIn("tests_ran", [g.kind for g in default_gates("python build.py")])

    def test_test_runners_with_paths_and_extensions(self):
        for command in (
            '"C:\\Program Files\\nodejs\\node.EXE" --test node_pass',
            '"C:\\Program Files\\Go\\bin\\go.EXE" test ./...',
            '"C:\\Python314\\python.exe" -m pytest -q',
            "npm.cmd test",
            "./gradlew.bat test",
        ):
            self.assertIn("tests_ran", [gate.kind for gate in default_gates(command)], command)

    def test_unknown_verdict_is_never_proven(self):
        cls = replace(self.cls, label="unknown")
        gate = Gate("v", "verdict_is", "blocking", {"labels": ["success"]})
        self.assertFalse(proven(evaluate_gates([gate], self.run, cls, ".")))

    def test_unknown_gate_kind_fails_closed(self):
        results = evaluate_gates([Gate("x", "nope", "blocking", {})], self.run, self.cls, ".")
        self.assertFalse(proven(results))
        self.assertIn("unknown gate kind", results[0].detail)

    def test_advisory_failure_does_not_block(self):
        gate = Gate("a", "output_contains", "advisory", {"value": "not there"})
        results = evaluate_gates([gate], self.run, self.cls, ".")
        self.assertFalse(results[0].passed)
        self.assertTrue(proven(results))

    def test_count_tests_parsers(self):
        self.assertEqual(count_tests("collected 5 items"), 5)
        self.assertEqual(count_tests("Ran 7 tests in 0.1s"), 7)
        self.assertEqual(count_tests("Tests run: 12, Failures: 0"), 12)
        self.assertEqual(count_tests("Tests: 3 passed, 3 total"), 3)
        self.assertEqual(count_tests("4 examples, 0 failures"), 4)
        self.assertEqual(count_tests("9 tests passed"), 9)
        self.assertEqual(count_tests("Passed!  - Failed: 0, Passed: 1, Skipped: 0\nTest Run Successful."), 1)
        self.assertEqual(count_tests("Failed!  - Failed: 1, Passed: 2, Skipped: 0\nTest Run Failed."), 3)
        self.assertEqual(count_tests("0% tests passed, 0 tests failed out of 0"), 0)
        self.assertEqual(count_tests("Ran 0 tests"), 0)
        self.assertIsNone(count_tests("nothing here"))

    def test_output_contains_and_not_contains(self):
        yes = evaluate_gates([Gate("c", "output_contains", "blocking", {"value": "PASSED"})], self.run, self.cls, ".")
        no = evaluate_gates([Gate("n", "output_not_contains", "blocking", {"value": "passed"})], self.run, self.cls, ".")
        self.assertTrue(yes[0].passed)
        self.assertFalse(no[0].passed)

    def test_output_matches_and_invalid_pattern(self):
        ok = evaluate_gates([Gate("m", "output_matches", "blocking", {"pattern": r"\d+ passed"})], self.run, self.cls, ".")
        bad = evaluate_gates([Gate("m", "output_matches", "blocking", {"pattern": "("})], self.run, self.cls, ".")
        self.assertTrue(ok[0].passed)
        self.assertFalse(bad[0].passed)
        self.assertIn("invalid pattern", bad[0].detail)

    def test_exit_code_gate(self):
        run = replace(self.run, exit_code=2)
        results = evaluate_gates([Gate("e", "exit_code_is", "blocking", {"codes": [0]})], run, self.cls, ".")
        self.assertFalse(results[0].passed)

    def test_timeout_fails_exit_gate(self):
        run = replace(self.run, exit_code=None, timed_out=True)
        results = evaluate_gates([Gate("e", "exit_code_is", "blocking", {"codes": [0]})], run, self.cls, ".")
        self.assertFalse(results[0].passed)

    def test_no_secrets_gate(self):
        run = replace(self.run, stdout="key AKIAIOSFODNN7EXAMPLE")
        results = evaluate_gates([Gate("s", "no_secrets", "blocking", {})], run, self.cls, ".")
        self.assertFalse(results[0].passed)
        self.assertIn("aws-access-key", results[0].detail)

    def test_no_error_markers_gate(self):
        run = replace(self.run, stderr="Traceback (most recent call last): boom")
        results = evaluate_gates([Gate("m", "no_error_markers", "blocking", {})], run, self.cls, ".")
        self.assertFalse(results[0].passed)

    def test_duration_and_bytes_gates(self):
        slow = evaluate_gates([Gate("d", "duration_ms_max", "blocking", {"max_ms": 5})], self.run, self.cls, ".")
        small = evaluate_gates([Gate("b", "stdout_bytes_min", "blocking", {"min_bytes": 1000})], self.run, self.cls, ".")
        self.assertFalse(slow[0].passed)
        self.assertFalse(small[0].passed)

    def test_file_exists_gate(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "out.txt"), "w").close()
            yes = evaluate_gates([Gate("f", "file_exists", "blocking", {"path": "out.txt"})], self.run, self.cls, tmp)
            no = evaluate_gates([Gate("f", "file_exists", "blocking", {"path": "missing.txt"})], self.run, self.cls, tmp)
            self.assertTrue(yes[0].passed)
            self.assertFalse(no[0].passed)

    def test_from_dict_validation(self):
        gate = Gate.from_dict({"id": "g", "kind": "verdict_is", "severity": "blocking", "params": {"labels": ["success"]}})
        self.assertEqual(gate.kind, "verdict_is")
        with self.assertRaises(GateError):
            Gate.from_dict({"kind": "verdict_is"})
        with self.assertRaises(GateError):
            Gate.from_dict({"id": "g", "kind": "verdict_is", "severity": "fatal"})

    def test_result_to_dict(self):
        r = evaluate_gates([Gate("c", "output_contains", "blocking", {"value": "passed"})], self.run, self.cls, ".")[0]
        self.assertEqual(set(r.to_dict()), {"id", "kind", "severity", "passed", "detail"})

    def test_count_tests_subtracts_deselected_and_skipped(self):
        self.assertEqual(count_tests("collected 5 items\n3 passed, 2 skipped in 0.01s"), 3)
        self.assertEqual(count_tests("collected 4 items\n\n4 deselected in 0.01s"), 0)
        self.assertEqual(count_tests("collected 2 items\n\n2 skipped in 0.01s"), 0)

    def test_count_tests_jest_and_go(self):
        self.assertEqual(count_tests("Tests:       2 skipped, 3 passed, 5 total"), 3)
        self.assertEqual(count_tests("--- PASS: TestAdd (0.00s)\n--- PASS: TestSub (0.00s)\nPASS\nok  \texample.com/pkg"), 2)
        self.assertEqual(count_tests("✔ answer (0.7ms)\n✖ other (0.1ms)"), 2)
        self.assertEqual(count_tests("TAP version 13\n# Subtest: answer\nok 1 - answer\n1..1\n# tests 1\n# pass 1\n# fail 0"), 1)
        self.assertEqual(count_tests("TAP version 13\n# Subtest: answer\nnot ok 1 - answer\n1..1"), 1)
        self.assertEqual(count_tests("ok  \texample.com/pkg\t0.02s"), 1)

    def test_server_error_and_truncation_gates(self):
        run = replace(self.run, stdout="HTTP/1.1 500 Internal Server Error")
        self.assertFalse(evaluate_gates([Gate("s", "no_server_errors", "blocking", {})], run, self.cls, ".")[0].passed)
        cut = replace(self.run, stdout="head\n[truncated]\ntail")
        self.assertFalse(evaluate_gates([Gate("t", "output_not_truncated", "blocking", {})], cut, self.cls, ".")[0].passed)
        self.assertTrue(evaluate_gates([Gate("t", "output_not_truncated", "blocking", {})], self.run, self.cls, ".")[0].passed)

    def test_default_gates_include_the_new_checks(self):
        kinds = [gate.kind for gate in default_gates("pytest")]
        self.assertIn("no_server_errors", kinds)
        self.assertIn("output_not_truncated", kinds)


if __name__ == "__main__":
    unittest.main()