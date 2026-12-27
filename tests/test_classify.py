import os
import unittest

from proof_mcp.classify import Classification, classify, detect_reasons


class ClassifyTests(unittest.TestCase):
    def test_zero_tests_is_not_success(self):
        c = classify("python -m unittest", 0, "Ran 0 tests in 0.000s\n\nOK", "")
        self.assertEqual(c.label, "unknown")
        self.assertIn("zero tests ran", c.reasons)
        self.assertTrue(c.advisory)

    def test_passing_tests_are_success(self):
        c = classify("python -m unittest", 0, "Ran 3 tests in 0.001s\n\nOK", "")
        self.assertEqual(c.label, "success")
        self.assertEqual(c.reasons, [])

    def test_failing_tests_are_failure(self):
        c = classify("python -m unittest", 1, "Ran 3 tests in 0.001s\n\nFAILED (failures=1)", "")
        self.assertEqual(c.label, "failure")
        self.assertIn("non-zero exit code 1", c.reasons)

    def test_empty_output_reason(self):
        c = classify("deploy.sh", 0, "", "")
        self.assertIn("no output", " ".join(c.reasons))

    def test_error_marker_in_stderr(self):
        c = classify("build.sh", 0, "done", "Traceback (most recent call last): boom")
        self.assertIn("error marker in stderr", c.reasons)

    def test_http_500_in_output(self):
        c = classify("curl -s api", 0, "HTTP/1.1 500 Internal Server Error", "")
        self.assertIn("server error status", " ".join(c.reasons))

    def test_truncated_output_reason(self):
        c = classify("cat big.log", 0, "first\n[truncated]\nlast", "")
        self.assertIn("truncated", " ".join(c.reasons))

    def test_timeout_reason(self):
        c = classify("sleep 30", None, "", "", timed_out=True)
        self.assertIn("timed out", " ".join(c.reasons))

    def test_clean_run_has_no_reasons(self):
        self.assertEqual(detect_reasons("pytest", 0, "collected 3 items\n3 passed in 0.01s", ""), [])

    def test_probabilities_sum_to_one(self):
        c = classify("pytest", 0, "3 passed", "")
        self.assertAlmostEqual(sum(c.probabilities.values()), 1.0, places=3)

    def test_to_dict_shape(self):
        d = classify("pytest", 0, "3 passed", "").to_dict()
        self.assertEqual(set(d), {"label", "confidence", "probabilities", "advisory", "reasons", "source", "detail"})
        self.assertEqual(d["source"], "model")

    def test_negative_rule_only_vetoes_success(self):
        c = classify("curl -s api", 0, '{"status": 503, "message": "down"}', "")
        self.assertEqual(c.label, "failure")
        self.assertEqual(c.source, "rules:http-5xx")
        blocker = classify("mvn test", 1, "ERROR: Could not transfer artifact: authentication failed", "")
        self.assertIn(blocker.label, ("blocked", "failure"))
        self.assertTrue(blocker.source.startswith(("model+rules:", "rules:")))

    def test_tests_passed_rule_needs_exit_zero(self):
        c = classify("pytest", 1, "collected 3 items\n3 passed", "")
        self.assertNotEqual(c.label, "success")

    def test_nothing_ran_is_unknown(self):
        c = classify("./gradlew test", 0, "NO-SOURCE\nSkipping task ':test' as it has no source files\nBUILD SUCCESSFUL", "")
        self.assertEqual(c.label, "unknown")
        self.assertEqual(c.source, "rules:nothing-ran")

    def test_rules_take_precedence_over_the_model(self):
        c = classify("mvn test", 0, "[INFO] Tests run: 12, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS", "")
        self.assertEqual(c.label, "success")
        self.assertEqual(c.source, "rules:tests-passed")
        self.assertEqual(c.confidence, 1.0)

    def test_classifier_unavailable_fails_closed(self):
        os.environ["PROOF_MCP_WEIGHTS"] = os.path.join(os.path.dirname(__file__), "no-such-weights.bin")
        try:
            c = classify("pytest", 0, "3 passed", "")
            self.assertEqual(c.label, "unknown")
            self.assertTrue(any("classifier unavailable" in r for r in c.reasons))
        finally:
            del os.environ["PROOF_MCP_WEIGHTS"]


if __name__ == "__main__":
    unittest.main()