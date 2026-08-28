import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "plugins" / "codex-agy-worker" / "scripts" / "agy_worker.py"
SCRIPTS = RUNNER.parent
sys.path.insert(0, str(SCRIPTS))

from agy_worker_lib.state import RunPaths, write_manifest  # noqa: E402


class StateTests(unittest.TestCase):
    def test_writes_atomic_readable_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = RunPaths.create(Path(tmp), "run-123")
            write_manifest(paths.manifest, {"schema_version": 1, "run_id": "run-123"})
            self.assertEqual(json.loads(paths.manifest.read_text()), {
                "run_id": "run-123",
                "schema_version": 1,
            })
            self.assertFalse(paths.manifest.with_suffix(".tmp").exists())


class DoctorCliTests(unittest.TestCase):
    def setUp(self):
        self.fake = ROOT / "tests" / "fake_agy.py"
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)
        self.repo_tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.repo_tmp.name)
        subprocess.run(["git", "init", "-b", "main", str(self.repo)], check=True, capture_output=True)

    def tearDown(self):
        self.repo_tmp.cleanup()

    def test_doctor_json_reports_runtime_and_live_models(self):
        result = subprocess.run(
            [sys.executable, str(RUNNER), "--agy-bin", str(self.fake), "doctor", "--repo", str(self.repo), "--json"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["agy_version"], "1.1.1")
        self.assertEqual(payload["models"], ["Gemini 3.5 Flash (High)"])
        self.assertTrue(payload["git_available"])
        self.assertTrue(payload["capabilities"]["mode"])
        self.assertTrue(payload["capabilities"]["effort"])
        self.assertEqual(payload["repository"], str(self.repo.resolve()))

    def test_cli_starts_direct_run_and_inspects_manifest(self):
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@example.com"], check=True)
        target = self.repo / "app.py"
        target.write_text("VALUE = 1\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "app.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-m", "initial"], check=True, capture_output=True)
        env = os.environ.copy()
        env["FAKE_AGY_CHANGES"] = json.dumps({"app.py": "VALUE = 2\n"})
        started = subprocess.run(
            [
                sys.executable, str(RUNNER), "--agy-bin", str(self.fake),
                "start", "--repo", str(self.repo), "--execution", "direct",
                "--allow", "app.py", "--prompt", "Change the value", "--task-class", "small",
            ],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(started.returncode, 0, started.stderr)
        manifest_path = Path(started.stdout.strip())
        run_id = json.loads(manifest_path.read_text())["run_id"]
        inspected = subprocess.run(
            [
                sys.executable, str(RUNNER), "inspect", run_id,
                "--repo", str(self.repo), "--json",
            ],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        self.assertEqual(json.loads(inspected.stdout)["status"], "needs_verification")


if __name__ == "__main__":
    unittest.main()
