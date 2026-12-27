import sys
import unittest

from proof_mcp.runner import run_command


class RunnerTests(unittest.TestCase):
    def test_captures_stdout_and_exit_code(self):
        r = run_command([sys.executable, "-c", "print('hi')"])
        self.assertEqual(r.exit_code, 0)
        self.assertEqual(r.stdout, "hi\n")
        self.assertFalse(r.timed_out)
        self.assertGreaterEqual(r.duration_ms, 0)

    def test_captures_stderr(self):
        r = run_command([sys.executable, "-c", "import sys; sys.stderr.write('bad\\n')"])
        self.assertEqual(r.exit_code, 0)
        self.assertEqual(r.stderr, "bad\n")

    def test_non_zero_exit(self):
        r = run_command([sys.executable, "-c", "import sys; sys.exit(3)"])
        self.assertEqual(r.exit_code, 3)

    def test_timeout_kills_process(self):
        r = run_command([sys.executable, "-c", "import time; time.sleep(30)"], timeout_ms=700)
        self.assertTrue(r.timed_out)
        self.assertIsNone(r.exit_code)

    def test_command_string_is_split_without_shell(self):
        r = run_command(command=f'"{sys.executable}" -c "print(1+1)"')
        self.assertEqual(r.stdout.strip(), "2")
        self.assertFalse(r.shell)

    def test_argv_wins_over_command(self):
        r = run_command([sys.executable, "-c", "print('argv')"], command="ignored")
        self.assertEqual(r.stdout.strip(), "argv")

    def test_cwd_is_used(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            r = run_command([sys.executable, "-c", "import os; print(os.getcwd())"], cwd=tmp)
            # The runner's path can be a short name (RUNNER~1); the directory name is the stable part.
            self.assertIn(Path(tmp).name.lower(), r.stdout.strip().lower())

    def test_env_override(self):
        r = run_command([sys.executable, "-c", "import os; print(os.environ['PROOF_TEST'])"], env={"PROOF_TEST": "42"})
        self.assertEqual(r.stdout.strip(), "42")

    def test_rejects_empty_argv(self):
        with self.assertRaises(ValueError):
            run_command([])

    def test_rejects_non_string_argv(self):
        with self.assertRaises(ValueError):
            run_command(["python", 1])

    def test_run_id_is_unique(self):
        a = run_command([sys.executable, "-c", "pass"])
        b = run_command([sys.executable, "-c", "pass"])
        self.assertNotEqual(a.run_id, b.run_id)


if __name__ == "__main__":
    unittest.main()