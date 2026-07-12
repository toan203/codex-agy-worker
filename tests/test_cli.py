import json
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
        self.assertEqual(payload["repository"], str(self.repo.resolve()))


if __name__ == "__main__":
    unittest.main()
