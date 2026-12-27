import json
import tempfile
import unittest
from pathlib import Path

from proof_mcp import __version__
from proof_mcp.bench import run_benchmark


class BenchTests(unittest.TestCase):
    def test_thresholds_pass(self):
        result = run_benchmark()
        self.assertGreaterEqual(result["classification"]["accuracy"], 0.90)
        self.assertGreaterEqual(result["green_broken"]["rate"], 0.90)
        self.assertLessEqual(result["controls"]["false_alarm_rate"], 0.10)
        self.assertEqual(result["green_broken"]["exit_code_baseline_flagged"], 0)
        self.assertTrue(result["thresholds_passed"])

    def test_writes_results_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.json"
            run_benchmark(out)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["version"], __version__)
            self.assertEqual(len(data["green_broken"]["scenarios"]), data["green_broken"]["n"])


if __name__ == "__main__":
    unittest.main()