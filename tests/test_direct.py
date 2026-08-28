import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins" / "codex-agy-worker" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from agy_worker_lib.workflow import (  # noqa: E402
    UnsafeRepositoryState,
    WorkerConfig,
    start_direct,
    start_review,
)


class TemporaryRepository:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test User")
        self.git("config", "user.email", "test@example.com")
        self.write("src/app.py", "VALUE = 1\n")
        self.write("README.md", "clean\n")
        self.git("add", ".")
        self.git("commit", "-m", "initial")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.path), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def write(self, relative, content):
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def close(self):
        self.temp.cleanup()


class DirectWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.repo = TemporaryRepository()
        self.fake = ROOT / "tests" / "fake_agy.py"
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)
        self.config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="small",
            timeout_seconds=5,
            print_timeout_seconds=4,
        )
        self.old_changes = os.environ.get("FAKE_AGY_CHANGES")

    def tearDown(self):
        if self.old_changes is None:
            os.environ.pop("FAKE_AGY_CHANGES", None)
        else:
            os.environ["FAKE_AGY_CHANGES"] = self.old_changes
        self.repo.close()

    def restore_env(self, key, old):
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old

    def set_changes(self, changes):
        os.environ["FAKE_AGY_CHANGES"] = json.dumps(changes)

    def load(self, manifest_path):
        return json.loads(Path(manifest_path).read_text())

    def test_direct_rejects_dirty_allowed_file(self):
        self.repo.write("src/app.py", "user change\n")
        with self.assertRaisesRegex(UnsafeRepositoryState, "already modified"):
            start_direct(
                self.repo.path, ["src/app.py"], "Make the change", self.config
            )

    def test_direct_rejects_dirty_file_when_repository_root_is_allowed(self):
        self.repo.write("README.md", "user change\n")
        with self.assertRaisesRegex(UnsafeRepositoryState, "already modified"):
            start_direct(self.repo.path, ["."], "Make the change", self.config)

    def test_direct_flags_out_of_scope_changes(self):
        self.set_changes({"src/app.py": "VALUE = 2\n", "README.md": "bad\n"})
        manifest = self.load(start_direct(
            self.repo.path, ["src/app.py"], "Make the change", self.config
        ))
        self.assertEqual(manifest["scope_violations"], ["README.md"])
        self.assertEqual(manifest["status"], "unsafe")

    def test_direct_clean_scoped_change_needs_codex_verification(self):
        self.set_changes({"src/app.py": "VALUE = 2\n"})
        manifest = self.load(start_direct(
            self.repo.path, ["src/app.py"], "Make the change", self.config
        ))
        self.assertEqual(manifest["changed_paths"], ["src/app.py"])
        self.assertEqual(manifest["status"], "needs_verification")
        self.assertEqual(manifest["execution_mode"], "direct")
        self.assertFalse(manifest["committed"])
        delegated_prompt = Path(manifest["prompt_path"]).read_text()
        self.assertIn("Use test-driven development", delegated_prompt)
        self.assertIn("Do not push", delegated_prompt)
        self.assertIn("already-approved bounded worker task", delegated_prompt)
        self.assertIn("Use installed skills selectively", delegated_prompt)
        self.assertIn("Do not run brainstorming", delegated_prompt)
        self.assertIn("Do not write a PRD", delegated_prompt)
        self.assertIn("Do not spawn subagents", delegated_prompt)
        self.assertIn("Make the change", delegated_prompt)

    def test_review_fails_if_repository_changes(self):
        self.set_changes({"unexpected.txt": "bad\n"})
        manifest = self.load(start_review(
            self.repo.path, "Review this repository", self.config
        ))
        self.assertEqual(manifest["status"], "unsafe")
        self.assertEqual(manifest["changed_paths"], ["unexpected.txt"])

    def test_review_surfaces_headless_permission_denial_in_stdout(self):
        models = ["Gemini 3.1 Pro (High)"]
        stderr = (
            'jetski: no output produced - a tool required the "command" '
            "permission that headless mode cannot prompt for, so it was auto-denied. "
            "Add an allow-rule under permissions.allow in settings.json."
        )
        self.set_changes({})
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            requested_model=models[0],
            timeout_seconds=5,
            print_timeout_seconds=4,
        )
        with patch.dict(os.environ, {
            "FAKE_AGY_MODELS": "\n".join(models),
            "FAKE_AGY_FAILURES": json.dumps({
                models[0]: {"exit_code": 0, "stderr": stderr}
            }),
        }, clear=False):
            manifest = self.load(start_review(
                self.repo.path, "Review this repository", config
            ))
        self.assertEqual(manifest["status"], "failed")
        self.assertFalse(manifest["empty_stdout"])
        self.assertEqual(
            manifest["attempts"][0]["classification"],
            "headless_permission_denied",
        )
        stdout = Path(manifest["stdout_path"]).read_text()
        archived_stdout = Path(manifest["attempts"][0]["stdout_path"]).read_text()
        for text in (stdout, archived_stdout):
            self.assertIn("AGY headless permission required", text)
            self.assertIn("Required permission: command", text)
            self.assertIn("permissions.allow", text)

    def test_review_surfaces_nonzero_headless_permission_denial_without_fallback(self):
        models = ["Gemini Pro (High)", "Gemini Flash (High)"]
        stderr = (
            'jetski: no output produced - a tool required the "command" '
            "permission that headless mode cannot prompt for, so it was auto-denied."
        )
        self.set_changes({})
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            requested_model=models[0],
            timeout_seconds=5,
            print_timeout_seconds=4,
            skip_agy_permissions=False,
        )
        with patch.dict(os.environ, {
            "FAKE_AGY_MODELS": "\n".join(models),
            "FAKE_AGY_FAILURES": json.dumps({
                models[0]: {"exit_code": 7, "stderr": stderr}
            }),
        }, clear=False):
            manifest = self.load(start_review(
                self.repo.path, "Review this repository", config
            ))
        self.assertEqual(manifest["status"], "failed")
        self.assertFalse(manifest["empty_stdout"])
        self.assertEqual(manifest["selected_model"], models[0])
        self.assertIsNone(manifest["fallback"])
        self.assertEqual(len(manifest["attempts"]), 1)
        self.assertEqual(
            manifest["attempts"][0]["classification"],
            "headless_permission_denied",
        )
        stdout = Path(manifest["stdout_path"]).read_text()
        archived_stdout = Path(manifest["attempts"][0]["stdout_path"]).read_text()
        for text in (stdout, archived_stdout):
            self.assertIn("AGY headless permission required", text)
            self.assertIn("Required permission: command", text)

    def test_review_uses_trusted_local_agy_permissions_by_default(self):
        args_file = Path(self.repo.temp.name).parent / "agy-args.json"
        self.set_changes({})
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            timeout_seconds=5,
            print_timeout_seconds=4,
        )
        with patch.dict(os.environ, {
            "FAKE_AGY_ARGS_FILE": str(args_file),
        }, clear=False):
            manifest = self.load(start_review(
                self.repo.path, "Review this repository", config
            ))
        self.assertEqual(manifest["status"], "completed")
        self.assertTrue(manifest["skip_agy_permissions"])
        self.assertTrue(manifest["dangerous_permissions_allowed"])
        self.assertEqual(manifest["agy_permissions_mode"], "trusted_local")
        self.assertFalse(manifest["agy_sandbox_enabled"])
        self.assertEqual(manifest["effort"], "high")
        self.assertTrue(manifest["effort_enabled"])
        args = json.loads(args_file.read_text())
        self.assertIn("--dangerously-skip-permissions", args)
        self.assertIn("--effort", args)
        self.assertEqual(args[args.index("--effort") + 1], "high")
        self.assertNotIn("--sandbox", args)
        prompt = Path(manifest["prompt_path"]).read_text()
        self.assertIn("--dangerously-skip-permissions is authorized", prompt)

    def test_review_prompt_allows_repo_internet_mcp_and_external_sources(self):
        self.set_changes({})
        manifest = self.load(start_review(
            self.repo.path, "Verify this change with evidence", self.config
        ))
        prompt = Path(manifest["prompt_path"]).read_text()
        self.assertIn("Read repository source code", prompt)
        self.assertIn("external source code", prompt)
        self.assertIn("Internet", prompt)
        self.assertIn("MCP tools", prompt)
        self.assertIn("Report which evidence sources you used", prompt)

    def test_review_can_enable_internal_subagents_and_teamwork(self):
        self.set_changes({})
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            requested_model="Gemini 3.5 Flash (High)",
            timeout_seconds=5,
            print_timeout_seconds=4,
            subagents_user_opt_in=True,
            subagents_allowed=True,
            subagents_reason="independent verification surfaces",
            teamwork_user_opt_in=True,
            teamwork_allowed=True,
            teamwork_reason="user requested Gemini teamwork for review",
        )
        manifest = self.load(start_review(
            self.repo.path, "Review this repository", config
        ))
        self.assertTrue(manifest["subagents_allowed"])
        self.assertEqual(manifest["subagents_max"], 3)
        self.assertTrue(manifest["teamwork_allowed"])
        prompt = Path(manifest["prompt_path"]).read_text()
        self.assertIn("at most 3 subagents", prompt)
        self.assertIn("/teamwork", prompt)
        self.assertIn("Review only. Do not modify files", prompt)

    def test_review_can_require_agy_permission_prompts_for_strict_mode(self):
        args_file = Path(self.repo.temp.name).parent / "agy-args.json"
        self.set_changes({})
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            timeout_seconds=5,
            print_timeout_seconds=4,
            skip_agy_permissions=False,
            agy_sandbox_enabled=True,
        )
        with patch.dict(os.environ, {
            "FAKE_AGY_ARGS_FILE": str(args_file),
        }, clear=False):
            manifest = self.load(start_review(
                self.repo.path, "Review this repository", config
            ))
        self.assertFalse(manifest["skip_agy_permissions"])
        self.assertFalse(manifest["dangerous_permissions_allowed"])
        self.assertEqual(manifest["agy_permissions_mode"], "strict_prompts")
        self.assertTrue(manifest["agy_sandbox_enabled"])
        args = json.loads(args_file.read_text())
        self.assertNotIn("--dangerously-skip-permissions", args)
        self.assertIn("--sandbox", args)

    def test_pro_high_falls_back_to_flash_high_before_any_change(self):
        old_models = os.environ.get("FAKE_AGY_MODELS")
        old_failure = os.environ.get("FAKE_AGY_FAIL_MODEL")
        os.environ["FAKE_AGY_MODELS"] = "Gemini Flash (High)\nGemini Pro (High)"
        os.environ["FAKE_AGY_FAIL_MODEL"] = "Gemini Pro (High)"
        self.set_changes({"src/app.py": "VALUE = 2\n"})
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            requested_model="Gemini Pro (High)",
            timeout_seconds=5,
            print_timeout_seconds=4,
        )
        try:
            manifest = self.load(start_direct(
                self.repo.path, ["src/app.py"], "Make the change", config
            ))
        finally:
            self.restore_env("FAKE_AGY_MODELS", old_models)
            self.restore_env("FAKE_AGY_FAIL_MODEL", old_failure)
        self.assertEqual(manifest["status"], "needs_verification")
        self.assertEqual(manifest["selected_model"], "Gemini Flash (High)")
        self.assertEqual(manifest["fallback"]["from"], "Gemini Pro (High)")
        self.assertEqual(manifest["fallback"]["to"], "Gemini Flash (High)")
        self.assertEqual(manifest["fallback"]["first_exit_code"], 9)

    def test_complex_run_records_ranked_attempts_and_skips_shared_quota(self):
        models = [
            "Claude Opus 4.6 (Thinking)",
            "Claude Sonnet 4.6 (Thinking)",
            "Gemini 3.1 Pro (High)",
            "Gemini 3.5 Flash (High)",
        ]
        failures = {
            models[0]: {"exit_code": 1, "stderr": "Individual quota reached"},
            models[2]: {"exit_code": 9, "stderr": "model unavailable"},
        }
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="complex",
            timeout_seconds=5,
            print_timeout_seconds=4,
        )
        self.set_changes({"src/app.py": "VALUE = 2\n"})
        with patch.dict(os.environ, {
            "FAKE_AGY_MODELS": "\n".join(models),
            "FAKE_AGY_FAILURES": json.dumps(failures),
        }, clear=False):
            manifest = self.load(start_direct(
                self.repo.path, ["src/app.py"], "Make the change", config
            ))
        self.assertEqual(manifest["selected_model"], models[3])
        self.assertEqual(
            [attempt["model"] for attempt in manifest["attempts"]],
            [models[0], models[2], models[3]],
        )
        self.assertIn(
            {"model": models[1], "reason": "shared_quota_exhausted"},
            manifest["skipped_models"],
        )
        self.assertEqual(manifest["schema_version"], 2)
        for index, attempt in enumerate(manifest["attempts"], start=1):
            self.assertIn("started_at", attempt)
            self.assertIn("finished_at", attempt)
            self.assertTrue(attempt["stdout_path"].endswith(f"stdout.attempt-{index}.txt"))
            self.assertTrue(attempt["stderr_path"].endswith(f"stderr.attempt-{index}.txt"))

    def test_guard_violation_stops_model_fallback(self):
        models = ["Gemini Pro (High)", "Gemini Flash (High)"]
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            requested_model=models[0],
            timeout_seconds=5,
            print_timeout_seconds=4,
        )
        self.set_changes({"src/app.py": "VALUE = 2\n"})
        with patch.dict(os.environ, {
            "FAKE_AGY_MODELS": "\n".join(models),
            "FAKE_AGY_FAILURES": json.dumps({
                models[0]: {
                    "exit_code": 97,
                    "stderr": "codex-agy-worker guard violation: git -C escaped",
                }
            }),
        }, clear=False):
            manifest = self.load(start_direct(
                self.repo.path, ["src/app.py"], "Make the change", config
            ))
        self.assertEqual(len(manifest["attempts"]), 1)
        self.assertEqual(manifest["attempts"][0]["classification"], "guard_violation")

    def test_process_start_failure_records_failed_manifest(self):
        self.set_changes({})
        with patch("agy_worker_lib.workflow.run_agy", side_effect=OSError("cannot start")):
            with self.assertRaisesRegex(OSError, "cannot start"):
                start_direct(
                    self.repo.path, ["src/app.py"], "Make the change", self.config
                )
        manifests = sorted(
            (self.repo.path / ".git" / "codex-agy-worker" / "runs").glob("*/manifest.json")
        )
        self.assertTrue(manifests)
        manifest = self.load(manifests[-1])
        self.assertEqual(manifest["status"], "failed")
        self.assertEqual(manifest["error"]["type"], "OSError")


if __name__ == "__main__":
    unittest.main()
