import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins" / "codex-agy-worker" / "scripts"
RUNNER = SCRIPTS / "agy_worker.py"
sys.path.insert(0, str(SCRIPTS))

from agy_worker_lib.workflow import (  # noqa: E402
    InvalidRunId,
    TargetMoved,
    UnsafeRepositoryState,
    VerificationRequired,
    WorkerConfig,
    cleanup,
    integrate,
    record_verification,
    start_isolated,
)
from agy_worker_lib.gitops import (  # noqa: E402
    UnsupportedDirtyPath,
    diff_fingerprint,
    scope_violations,
)


class IsolatedWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.repo_temp = tempfile.TemporaryDirectory()
        self.worker_temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.repo_temp.name)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test User")
        self.git("config", "user.email", "test@example.com")
        (self.repo / "app.py").write_text("VALUE = 1\n")
        self.git("add", "app.py")
        self.git("commit", "-m", "initial")
        self.starting_commit = self.git("rev-parse", "HEAD")
        self.fake = ROOT / "tests" / "fake_agy.py"
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)
        self.config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            timeout_seconds=5,
            print_timeout_seconds=4,
            worktree_root=Path(self.worker_temp.name),
        )
        self.old_changes = os.environ.get("FAKE_AGY_CHANGES")
        self.old_args_file = os.environ.get("FAKE_AGY_ARGS_FILE")
        self.args_file = Path(self.worker_temp.name) / "agy-args.json"
        os.environ["FAKE_AGY_CHANGES"] = json.dumps({"app.py": "VALUE = 2\n"})
        os.environ["FAKE_AGY_ARGS_FILE"] = str(self.args_file)
        self.manifests = []

    def tearDown(self):
        if self.old_changes is None:
            os.environ.pop("FAKE_AGY_CHANGES", None)
        else:
            os.environ["FAKE_AGY_CHANGES"] = self.old_changes
        if self.old_args_file is None:
            os.environ.pop("FAKE_AGY_ARGS_FILE", None)
        else:
            os.environ["FAKE_AGY_ARGS_FILE"] = self.old_args_file
        for manifest_path in self.manifests:
            manifest = json.loads(Path(manifest_path).read_text())
            worker = Path(manifest["worker_worktree"])
            if worker.exists():
                subprocess.run(
                    ["git", "-C", str(self.repo), "worktree", "remove", "--force", str(worker)],
                    capture_output=True,
                )
            subprocess.run(
                ["git", "-C", str(self.repo), "branch", "-D", manifest["worker_branch"]],
                capture_output=True,
            )
        self.worker_temp.cleanup()
        self.repo_temp.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def start(self):
        manifest_path = start_isolated(
            self.repo, ["app.py"], "Change the value", self.config
        )
        self.manifests.append(manifest_path)
        return manifest_path, json.loads(Path(manifest_path).read_text())

    def test_start_creates_uncommitted_worker_branch_and_worktree(self):
        _, manifest = self.start()
        self.assertTrue(Path(manifest["worker_worktree"]).is_dir())
        self.assertTrue(manifest["worker_branch"].startswith("codex/agy/"))
        worker_head = subprocess.run(
            ["git", "-C", manifest["worker_worktree"], "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        self.assertEqual(worker_head, self.starting_commit)
        self.assertEqual(manifest["status"], "needs_verification")
        self.assertFalse(manifest["committed"])
        args = json.loads(self.args_file.read_text())
        add_dir_index = args.index("--add-dir")
        self.assertEqual(Path(args[add_dir_index + 1]).resolve(), Path(manifest["worker_worktree"]).resolve())

    def test_opted_in_isolated_run_allows_three_internal_subagents(self):
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="complex",
            timeout_seconds=5,
            print_timeout_seconds=4,
            worktree_root=Path(self.worker_temp.name),
            subagents_user_opt_in=True,
            subagents_allowed=True,
            subagents_reason="three independent implementation areas",
        )
        manifest_path = start_isolated(
            self.repo, ["app.py"], "Change the value", config
        )
        self.manifests.append(manifest_path)
        manifest = json.loads(Path(manifest_path).read_text())
        self.assertTrue(manifest["subagents_user_opt_in"])
        self.assertTrue(manifest["subagents_allowed"])
        self.assertEqual(manifest["subagents_max"], 3)
        self.assertEqual(manifest["selected_model"], "Gemini 3.5 Flash (High)")
        prompt = Path(manifest["prompt_path"]).read_text()
        self.assertIn("at most 3 subagents", prompt)
        self.assertIn("must not delegate further", prompt)

    def test_opted_in_isolated_run_can_skip_agy_permission_prompts(self):
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="complex",
            timeout_seconds=5,
            print_timeout_seconds=4,
            worktree_root=Path(self.worker_temp.name),
            dangerous_permissions_user_opt_in=True,
            dangerous_permissions_allowed=True,
            dangerous_permissions_reason="large isolated implementation needs uninterrupted tool use",
        )
        manifest_path = start_isolated(
            self.repo, ["app.py"], "Change the value", config
        )
        self.manifests.append(manifest_path)
        manifest = json.loads(Path(manifest_path).read_text())
        self.assertTrue(manifest["dangerous_permissions_user_opt_in"])
        self.assertTrue(manifest["dangerous_permissions_allowed"])
        self.assertEqual(manifest["agy_permissions_mode"], "trusted_local")
        self.assertEqual(
            manifest["dangerous_permissions_reason"],
            "large isolated implementation needs uninterrupted tool use",
        )
        args = json.loads(self.args_file.read_text())
        self.assertIn("--dangerously-skip-permissions", args)
        prompt = Path(manifest["prompt_path"]).read_text()
        self.assertIn("--dangerously-skip-permissions is authorized", prompt)
        self.assertIn("Git and remote command guardrails still apply", prompt)

    def test_dangerous_permissions_require_opt_in_and_reason(self):
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="complex",
            timeout_seconds=5,
            print_timeout_seconds=4,
            worktree_root=Path(self.worker_temp.name),
            dangerous_permissions_allowed=True,
        )
        with self.assertRaisesRegex(UnsafeRepositoryState, "dangerously-skip-permissions"):
            start_isolated(self.repo, ["app.py"], "Change the value", config)

    def test_gemini_complex_run_can_enable_teamwork(self):
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="complex",
            requested_model="Gemini 3.5 Flash (High)",
            timeout_seconds=5,
            print_timeout_seconds=4,
            worktree_root=Path(self.worker_temp.name),
            teamwork_user_opt_in=True,
            teamwork_allowed=True,
            teamwork_reason="user requested Gemini teamwork for a partitionable task",
        )
        manifest_path = start_isolated(
            self.repo, ["app.py"], "Change the value", config
        )
        self.manifests.append(manifest_path)
        manifest = json.loads(Path(manifest_path).read_text())
        self.assertTrue(manifest["teamwork_user_opt_in"])
        self.assertTrue(manifest["teamwork_allowed"])
        self.assertEqual(
            manifest["teamwork_reason"],
            "user requested Gemini teamwork for a partitionable task",
        )
        self.assertEqual(manifest["selected_model"], "Gemini 3.5 Flash (High)")
        prompt = Path(manifest["prompt_path"]).read_text()
        self.assertIn("/teamwork", prompt)
        self.assertIn("at most 3 internal teammates", prompt)

    def test_teamwork_requires_gemini_model(self):
        old_models = os.environ.get("FAKE_AGY_MODELS")
        os.environ["FAKE_AGY_MODELS"] = "\n".join(
            ["Claude Opus 4.6 (Thinking)", "Gemini 3.5 Flash (High)"]
        )
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="complex",
            timeout_seconds=5,
            print_timeout_seconds=4,
            worktree_root=Path(self.worker_temp.name),
            teamwork_user_opt_in=True,
            teamwork_allowed=True,
            teamwork_reason="user requested Gemini teamwork for a partitionable task",
        )
        try:
            with self.assertRaisesRegex(UnsafeRepositoryState, "Gemini"):
                start_isolated(self.repo, ["app.py"], "Change the value", config)
        finally:
            if old_models is None:
                os.environ.pop("FAKE_AGY_MODELS", None)
            else:
                os.environ["FAKE_AGY_MODELS"] = old_models

    def test_integration_requires_verification(self):
        manifest_path, _ = self.start()
        with self.assertRaises(VerificationRequired):
            integrate(self.repo, Path(manifest_path).parent.name, "feat: worker change")

    def test_run_id_rejects_path_traversal(self):
        with self.assertRaises(InvalidRunId):
            record_verification(self.repo, "../../outside", ["test"], passed=True)

    def test_diff_fingerprint_hashes_symlink_itself_not_external_target(self):
        (self.repo / "link").symlink_to("/definitely/missing/external-secret")
        self.assertRegex(diff_fingerprint(self.repo), r"^[0-9a-f]{64}$")

    def test_diff_fingerprint_is_stable_when_new_file_is_staged(self):
        (self.repo / "new.py").write_text("VALUE = 2\n")
        before = diff_fingerprint(self.repo)
        self.git("add", "new.py")
        self.assertEqual(diff_fingerprint(self.repo), before)

    def test_diff_fingerprint_has_unambiguous_entry_boundaries(self):
        (self.repo / "a").write_bytes(b"x\x00b\x00F\x000\x00y")
        one_file = diff_fingerprint(self.repo)
        (self.repo / "a").write_bytes(b"x")
        (self.repo / "b").write_bytes(b"y")
        self.assertNotEqual(diff_fingerprint(self.repo), one_file)

    def test_diff_fingerprint_rejects_nested_repository(self):
        nested = self.repo / "nested"
        nested.mkdir()
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        (nested / "file.txt").write_text("nested\n")
        with self.assertRaisesRegex(UnsupportedDirtyPath, "nested"):
            diff_fingerprint(self.repo)

    def test_repository_root_scope_allows_every_changed_path(self):
        self.assertEqual(scope_violations(["app.py", "src/other.py"], ["."]), [])

    def test_isolated_rejects_dirty_file_when_repository_root_is_allowed(self):
        (self.repo / "user.txt").write_text("user change\n")
        with self.assertRaisesRegex(UnsafeRepositoryState, "already modified"):
            start_isolated(self.repo, ["."], "Change the repository", self.config)

    def test_relative_worktree_root_is_resolved_once(self):
        relative_root = Path(os.path.relpath(self.worker_temp.name, Path.cwd()))
        config = WorkerConfig(
            agy_bin=str(self.fake),
            task_class="normal",
            timeout_seconds=5,
            print_timeout_seconds=4,
            worktree_root=relative_root,
        )
        manifest_path = start_isolated(
            self.repo, ["app.py"], "Change the value", config
        )
        self.manifests.append(manifest_path)
        manifest = json.loads(Path(manifest_path).read_text())
        self.assertTrue(Path(manifest["worker_worktree"]).is_absolute())
        self.assertEqual(Path(manifest["worker_worktree"]).parent, Path(self.worker_temp.name).resolve())

    def test_new_file_integrates_after_verification(self):
        os.environ["FAKE_AGY_CHANGES"] = json.dumps({"new.py": "VALUE = 2\n"})
        manifest_path = start_isolated(
            self.repo, ["new.py"], "Create a new file", self.config
        )
        self.manifests.append(manifest_path)
        run_id = Path(manifest_path).parent.name
        record_verification(self.repo, run_id, ["python3 -m unittest"], passed=True)
        integrate(self.repo, run_id, "feat: add new file")
        self.assertEqual((self.repo / "new.py").read_text(), "VALUE = 2\n")

    def test_active_branch_change_blocks_integration(self):
        manifest_path, _ = self.start()
        run_id = Path(manifest_path).parent.name
        record_verification(self.repo, run_id, ["python3 -m unittest"], passed=True)
        self.git("switch", "-c", "other", self.starting_commit)
        with self.assertRaises(TargetMoved):
            integrate(self.repo, run_id, "feat: worker change")
        self.assertEqual(self.git("rev-parse", "main"), self.starting_commit)

    def test_force_failed_cleanup_removes_preserved_worker(self):
        manifest_path, manifest = self.start()
        run_id = Path(manifest_path).parent.name
        cleanup(self.repo, run_id, force_failed=True)
        cleaned = json.loads(Path(manifest_path).read_text())
        self.assertTrue(cleaned["cleaned_up"])
        self.assertEqual(cleaned["status"], "abandoned")
        self.assertFalse(Path(manifest["worker_worktree"]).exists())

    def test_target_movement_blocks_integration(self):
        manifest_path, _ = self.start()
        run_id = Path(manifest_path).parent.name
        record_verification(self.repo, run_id, ["python3 -m unittest"], passed=True)
        (self.repo / "other.txt").write_text("advance\n")
        self.git("add", "other.txt")
        self.git("commit", "-m", "advance target")
        with self.assertRaises(TargetMoved):
            integrate(self.repo, run_id, "feat: worker change")

    def test_success_fast_forwards_then_cleans_worker(self):
        manifest_path, manifest = self.start()
        run_id = Path(manifest_path).parent.name
        record_verification(self.repo, run_id, ["python3 -m unittest"], passed=True)
        integrate(self.repo, run_id, "feat: worker change")
        integrated = json.loads(Path(manifest_path).read_text())
        self.assertTrue(integrated["integrated"])
        self.assertEqual((self.repo / "app.py").read_text(), "VALUE = 2\n")
        self.assertNotEqual(self.git("rev-parse", "HEAD"), self.starting_commit)
        cleanup(self.repo, run_id)
        cleaned = json.loads(Path(manifest_path).read_text())
        self.assertTrue(cleaned["cleaned_up"])
        self.assertFalse(Path(manifest["worker_worktree"]).exists())
        branches = self.git("branch", "--list", manifest["worker_branch"])
        self.assertEqual(branches, "")

    def test_cli_routes_full_isolated_lifecycle(self):
        env = os.environ.copy()
        env["FAKE_AGY_CHANGES"] = json.dumps({"app.py": "VALUE = 2\n"})
        args_file = Path(self.worker_temp.name) / "cli-args.json"
        env["FAKE_AGY_ARGS_FILE"] = str(args_file)
        started = subprocess.run(
            [
                sys.executable, str(RUNNER), "--agy-bin", str(self.fake),
                "start", "--repo", str(self.repo), "--execution", "isolated",
                "--allow", "app.py", "--prompt", "Change the value",
                "--task-class", "complex",
                "--model", "Gemini 3.5 Flash (High)",
                "--worktree-root", self.worker_temp.name,
                "--dangerous-permissions-user-opt-in",
                "--allow-dangerous-permissions",
                "--dangerous-permissions-reason", "large isolated run",
                "--teamwork-user-opt-in",
                "--allow-teamwork",
                "--teamwork-reason", "user requested Gemini teamwork",
            ],
            env=env, check=False, capture_output=True, text=True,
        )
        self.assertEqual(started.returncode, 0, started.stderr)
        manifest_path = Path(started.stdout.strip())
        self.manifests.append(manifest_path)
        manifest = json.loads(manifest_path.read_text())
        self.assertTrue(manifest["dangerous_permissions_allowed"])
        self.assertTrue(manifest["teamwork_allowed"])
        self.assertIn("--dangerously-skip-permissions", json.loads(args_file.read_text()))
        run_id = manifest_path.parent.name
        for command in (
            ["verify", run_id, "--repo", str(self.repo), "--passed", "--command", "python3 -m unittest"],
            ["integrate", run_id, "--repo", str(self.repo), "--message", "feat: worker change"],
            ["cleanup", run_id, "--repo", str(self.repo)],
        ):
            completed = subprocess.run(
                [sys.executable, str(RUNNER), *command],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual((self.repo / "app.py").read_text(), "VALUE = 2\n")


if __name__ == "__main__":
    unittest.main()
