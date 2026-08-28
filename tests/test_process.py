import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins" / "codex-agy-worker" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from agy_worker_lib.process import (  # noqa: E402
    build_agy_command,
    create_command_guards,
    run_agy,
    sanitized_environment,
)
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

    def test_sanitized_environment_preserves_proxy_configuration(self):
        old_values = {key: os.environ.get(key) for key in ("HTTPS_PROXY", "NO_PROXY")}
        os.environ["HTTPS_PROXY"] = "http://proxy.example:8080"
        os.environ["NO_PROXY"] = "localhost,127.0.0.1"
        try:
            env = sanitized_environment()
        finally:
            for key, value in old_values.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(env["HTTPS_PROXY"], "http://proxy.example:8080")
        self.assertEqual(env["NO_PROXY"], "localhost,127.0.0.1")

    def test_preserves_multiline_and_dash_prefixed_prompt_argument(self):
        prompt = "-review this\nwith exact formatting"
        run_agy(self.command("echo-args", "--print", prompt), self.paths, 5)
        self.assertEqual(self.paths.stdout.read_text(), f"--print\n{prompt}\n")

    def test_builds_command_with_optional_reasoning_effort(self):
        command = build_agy_command(
            "agy",
            "gemini-3.7-flash-high",
            "plan",
            "review",
            60,
            effort="high",
        )
        self.assertEqual(
            command[:6],
            ["agy", "--model", "gemini-3.7-flash-high", "--effort", "high", "--mode"],
        )

    def test_timeout_kills_process_group_and_preserves_partial_output(self):
        result = run_agy(self.command("spawn-and-hang"), self.paths, 0.2)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.termination_reason, "timeout")
        self.assertIn("started", self.paths.stdout.read_text())
        self.assertLess(result.duration_seconds, 7)

    def test_command_guards_allow_git_inspection_and_block_remote_writes(self):
        subprocess.run(["git", "init", "-q", self.temp.name], check=True)
        subprocess.run(["git", "-C", self.temp.name, "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", self.temp.name, "config", "user.email", "test@example.invalid"], check=True)
        tracked = Path(self.temp.name) / "tracked.txt"
        tracked.write_text("needle\n")
        (Path(self.temp.name) / ".gitattributes").write_text("tracked.txt diff=evil\n")
        subprocess.run(["git", "-C", self.temp.name, "add", "tracked.txt", ".gitattributes"], check=True)
        subprocess.run(["git", "-C", self.temp.name, "commit", "-qm", "base"], check=True)
        os.environ["AGY_WORKER_TEST_SECRET_TOKEN"] = "must-not-leak"
        try:
            env = create_command_guards(self.paths, Path(self.temp.name))
        finally:
            os.environ.pop("AGY_WORKER_TEST_SECRET_TOKEN", None)
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertNotIn("AGY_WORKER_REAL_GIT", env)
        self.assertNotIn("AGY_WORKER_TEST_SECRET_TOKEN", env)
        status = subprocess.run(
            ["git", "--version"], env=env, check=False, capture_output=True, text=True
        )
        self.assertEqual(status.returncode, 0, status.stderr)
        blocked = subprocess.run(
            ["git", "-C", self.temp.name, "push", "origin", "main"],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(blocked.returncode, 97)
        self.assertIn("blocked", blocked.stderr.lower())
        config_injection = subprocess.run(
            ["git", "-c", "core.fsmonitor=/tmp/not-allowed", "status"],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(config_injection.returncode, 97)
        with tempfile.TemporaryDirectory() as outside:
            escaped = subprocess.run(
                ["git", "-C", outside, "status"],
                env=env, check=False, capture_output=True, text=True,
            )
        self.assertEqual(escaped.returncode, 97)
        for command in ("gh", "glab"):
            remote_cli = subprocess.run(
                [command, "repo", "create"], env=env, check=False, capture_output=True, text=True
            )
            self.assertEqual(remote_cli.returncode, 97)

        marker = Path(self.temp.name) / "pager-marker"
        pager = f"sh -c 'touch {marker}'"
        for option in (
            f"--open-files-in-pager={pager}",
            f"-O{pager}",
        ):
            attempted = subprocess.run(
                ["git", "-C", self.temp.name, "grep", option, "needle"],
                env=env, check=False, capture_output=True, text=True,
            )
            self.assertEqual(attempted.returncode, 97, attempted.stderr)
            self.assertFalse(marker.exists())

        for command in (
            ["git", "-C", self.temp.name, "diff", "--ext-diff"],
            ["git", "-C", self.temp.name, "show", "--textconv", "HEAD"],
        ):
            attempted = subprocess.run(
                command, env=env, check=False, capture_output=True, text=True
            )
            self.assertEqual(attempted.returncode, 97, attempted.stderr)

        configured_marker = Path(self.temp.name) / "configured-textconv-marker"
        textconv = f"sh -c 'touch {configured_marker}; cat \"$1\"' -"
        subprocess.run(
            ["git", "-C", self.temp.name, "config", "diff.evil.textconv", textconv],
            check=True,
        )
        safe_show = subprocess.run(
            ["git", "-C", self.temp.name, "show", "HEAD"],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(safe_show.returncode, 0, safe_show.stderr)
        self.assertFalse(configured_marker.exists())

        fsmonitor_marker = Path(self.temp.name) / "fsmonitor-marker"
        fsmonitor = f"sh -c 'touch {fsmonitor_marker}; exit 0'"
        subprocess.run(
            ["git", "-C", self.temp.name, "config", "core.fsmonitor", fsmonitor],
            check=True,
        )
        safe_status = subprocess.run(
            ["git", "-C", self.temp.name, "status", "--short"],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(safe_status.returncode, 0, safe_status.stderr)
        self.assertFalse(fsmonitor_marker.exists())

        output_path = Path(self.temp.name) / "diff-output"
        blocked_output = subprocess.run(
            ["git", "-C", self.temp.name, "diff", f"--output={output_path}"],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(blocked_output.returncode, 97, blocked_output.stderr)
        self.assertFalse(output_path.exists())


if __name__ == "__main__":
    unittest.main()
