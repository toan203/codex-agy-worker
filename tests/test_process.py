import stat
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins" / "codex-agy-worker" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from agy_worker_lib.process import run_agy  # noqa: E402
from agy_worker_lib.state import RunPaths  # noqa: E402


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.paths = RunPaths.create(Path(self.temp.name), "process-test")
        self.fake = ROOT / "tests" / "fake_agy.py"
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)

    def tearDown(self):
        self.temp.cleanup()

    def command(self, mode, *args):
        return [str(self.fake), "__test__", mode, *args]

    def test_captures_stdout_and_stderr_separately(self):
        result = run_agy(self.command("split-output"), self.paths, 5)
        self.assertEqual(self.paths.stdout.read_text(), "answer\n")
        self.assertEqual(self.paths.stderr.read_text(), "diagnostic\n")
        self.assertEqual(result.exit_code, 0)
        self.assertFalse(result.timed_out)

    def test_empty_success_is_indeterminate(self):
        result = run_agy(self.command("empty-success"), self.paths, 5)
        self.assertEqual(result.exit_code, 0)
        self.assertTrue(result.empty_stdout)

    def test_preserves_multiline_and_dash_prefixed_prompt_argument(self):
        prompt = "-review this\nwith exact formatting"
        run_agy(self.command("echo-args", "--print", prompt), self.paths, 5)
        self.assertEqual(self.paths.stdout.read_text(), f"--print\n{prompt}\n")

    def test_timeout_kills_process_group_and_preserves_partial_output(self):
        result = run_agy(self.command("spawn-and-hang"), self.paths, 0.2)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.termination_reason, "timeout")
        self.assertIn("started", self.paths.stdout.read_text())
        self.assertLess(result.duration_seconds, 7)


if __name__ == "__main__":
    unittest.main()
