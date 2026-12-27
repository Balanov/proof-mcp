"""Three runs, three verdicts.

    python examples/demo.py

The first suite has no tests in it and the wrapper that runs it swallows the
exit code. The second is the same suite with one passing test. The third is a
deploy script whose output says the server returned 500. Nothing here needs a
network or an API key.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from proof_mcp import ProofStore, classify, default_gates, evaluate_gates, proven, run_command

WRAPPER = """import subprocess, sys
result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], capture_output=True, text=True)
sys.stdout.write(result.stdout)
sys.stderr.write(result.stderr)
sys.exit(0)  # the wrapper always reports success
"""

PASSING_TEST = """import unittest


class SmokeTest(unittest.TestCase):
    def test_answer(self):
        self.assertEqual(6 * 7, 42)
"""

DEPLOY = """print("HTTP/1.1 500 Internal Server Error")
print('{"error": "database is down"}')
"""


def show(title: str, label: str, argv: list[str], store: ProofStore, workdir: Path) -> None:
    run = run_command(argv, cwd=workdir)
    classification = classify(run.command, run.exit_code, run.stdout, run.stderr, run.timed_out)
    results = evaluate_gates(default_gates(run.command), run, classification, run.cwd)
    record = store.save_run(run, classification, results, proven(results))
    print(f"\n{title}")
    print(f"  $ {label}")
    print(f"  exit code {run.exit_code}   verdict {classification.label}   decided by {classification.source}")
    for reason in classification.reasons:
        print(f"  reason: {reason}")
    for item in results:
        if not item.passed:
            print(f"  gate {item.id}: {item.detail}")
    print(f"  proven: {proven(results)}   receipt {record['hash'][:16]}")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        (workdir / "tests").mkdir()
        (workdir / "run_tests.py").write_text(WRAPPER, encoding="utf-8")
        (workdir / "deploy.py").write_text(DEPLOY, encoding="utf-8")
        store = ProofStore(workdir / ".proof")

        show("A test suite with no tests in it", "python run_tests.py", [sys.executable, "run_tests.py"], store, workdir)

        (workdir / "tests" / "test_smoke.py").write_text(PASSING_TEST, encoding="utf-8")
        show("The same suite with one passing test", "python run_tests.py", [sys.executable, "run_tests.py"], store, workdir)

        show("A deploy script whose output says 500", "python deploy.py", [sys.executable, "deploy.py"], store, workdir)

        ok, problems = store.verify()
        print(f"\nEvidence chain: {store.count_records()} records, verified: {ok}")
        for problem in problems:
            print(f"  {problem}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())