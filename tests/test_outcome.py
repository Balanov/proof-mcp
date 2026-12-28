import unittest

from proof_mcp.outcome import decide


class OutcomeRuleTests(unittest.TestCase):
    def decide(self, command, exit_code, stdout="", stderr="", timed_out=False):
        return decide(command, exit_code, stdout, stderr, timed_out)

    def test_timeout_is_blocked(self):
        outcome = self.decide("sleep 30", None, timed_out=True)
        self.assertEqual((outcome.label, outcome.source), ("blocked", "rules:timeout"))

    def test_zero_tests_is_unknown(self):
        for text in ("Ran 0 tests in 0.000s\n\nOK", "collected 0 items", "Tests run: 0, Failures: 0", "No tests found"):
            outcome = self.decide("pytest", 0, text)
            self.assertEqual(outcome.label, "unknown", text)
            self.assertEqual(outcome.source, "rules:zero-tests")

    def test_mismatch_is_failure(self):
        outcome = self.decide("./check.sh", 0, "expected 42, got 7")
        self.assertEqual(outcome.label, "failure")
        self.assertIn("expected 42, got 7", outcome.detail)

    def test_matching_expected_and_got_is_not_a_rule(self):
        self.assertIsNone(self.decide("./check.sh", 0, "expected 42, got 42"))

    def test_http_5xx_is_failure(self):
        for text in ("HTTP/1.1 500 Internal Server Error", '{"status": 503, "message": "down"}', "status code: 502"):
            outcome = self.decide("curl -s api", 0, text)
            self.assertEqual(outcome.label, "failure", text)
            self.assertEqual(outcome.source, "rules:http-5xx")

    def test_http_200_is_not_a_rule(self):
        self.assertIsNone(self.decide("curl -s api", 0, 'HTTP/1.1 200 OK\n{"status": "ok"}'))

    def test_error_marker_is_failure_or_blocked(self):
        failure = self.decide("python build.py", 0, "done", "Traceback (most recent call last): boom")
        self.assertEqual(failure.label, "failure")
        blocked = self.decide("./migrate.sh", 0, "finished", "ERROR: could not connect to database")
        self.assertEqual(blocked.label, "blocked")

    def test_truncated_is_unknown(self):
        outcome = self.decide("cat report.txt", 0, "head\n[truncated]\ntail")
        self.assertEqual((outcome.label, outcome.source), ("unknown", "rules:truncated"))

    def test_reported_failures_are_failure(self):
        for text in ("3 passed, 1 failed in 0.02s", "Tests run: 5, Failures: 1", "FAILED (failures=2)", "Checked 42 files. 3 problems found."):
            outcome = self.decide("pytest", 0, text)
            self.assertEqual(outcome.label, "failure", text)

    def test_node_tap_output(self):
        passing = "TAP version 13\n# Subtest: answer\nok 1 - answer\n1..1\n# tests 1\n# pass 1\n# fail 0"
        failing = "TAP version 13\n# Subtest: answer\nnot ok 1 - answer\n1..1\n# tests 1\n# pass 0\n# fail 1"
        self.assertEqual(self.decide("node --test x.test.js", 0, passing).label, "success")
        self.assertEqual(self.decide("node --test x.test.js", 0, failing).label, "failure")

    def test_node_marks_without_a_summary(self):
        self.assertEqual(self.decide("node --test x.test.js", 0, "✖ answer (0.8ms)").label, "failure")
        self.assertEqual(self.decide("node --test x.test.js", 0, "✔ answer (0.7ms)").label, "success")

    def test_passing_tests_are_success(self):
        cases = (
            ("pytest -q", "collected 3 items\n\n3 passed in 0.01s"),
            ("python -m unittest", "Ran 7 tests in 0.01s\n\nOK"),
            ("mvn test", "[INFO] Tests run: 12, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS"),
            ("npm test", "Tests:       5 passed, 5 total"),
            ("go test -v ./...", "--- PASS: TestAdd (0.00s)\nPASS\nok  \texample.com/pkg"),
            ("rspec", "4 examples, 0 failures"),
        )
        for command, text in cases:
            outcome = self.decide(command, 0, text)
            self.assertEqual(outcome.label, "success", text)
            self.assertEqual(outcome.source, "rules:tests-passed")

    def test_success_phrases(self):
        for text in ("BUILD SUCCESSFUL in 3s", "Checked 42 files. No problems found.", "All checks passed."):
            outcome = self.decide("make build", 0, text)
            self.assertEqual(outcome.label, "success", text)

    def test_unknown_output_has_no_rule(self):
        self.assertIsNone(self.decide("python build.py", 0, "built 12 targets"))
        self.assertIsNone(self.decide("./deploy.sh", 0, ""))


if __name__ == "__main__":
    unittest.main()