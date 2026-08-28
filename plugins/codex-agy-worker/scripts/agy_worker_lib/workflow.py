"""Review and implementation workflows supervised by Codex."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .gitops import (
    capture_baseline,
    branch_exists,
    changes_since,
    current_dirty_paths,
    diff_fingerprint,
    git,
    normalize_allowed_paths,
    path_is_allowed,
    resolve_repo,
    scope_violations,
    worktree_paths,
)
from .models import (
    discover_models,
    fallback_candidates,
    model_kind,
    probe_capabilities,
    select_model,
)
from .process import RunResult, build_agy_command, create_command_guards, run_agy
from .state import RunPaths, write_manifest


class UnsafeRepositoryState(RuntimeError):
    """Raised when delegation could overwrite or misattribute user work."""


class VerificationRequired(RuntimeError):
    """Raised when isolated work has not passed independent verification."""


class TargetMoved(RuntimeError):
    """Raised when the target branch no longer points to the recorded base."""


class InvalidRunId(RuntimeError):
    """Raised when a run identifier is not a safe path component."""


@dataclass(frozen=True)
class WorkerConfig:
    agy_bin: str = "agy"
    task_class: str = "normal"
    requested_model: str | None = None
    effort: str = "high"
    timeout_seconds: float = 600
    print_timeout_seconds: float = 540
    worktree_root: Path | None = None
    skip_agy_permissions: bool = True
    agy_sandbox_enabled: bool = False
    subagents_user_opt_in: bool = False
    subagents_allowed: bool = False
    subagents_reason: str | None = None
    dangerous_permissions_user_opt_in: bool = False
    dangerous_permissions_allowed: bool = False
    dangerous_permissions_reason: str | None = None
    teamwork_user_opt_in: bool = False
    teamwork_allowed: bool = False
    teamwork_reason: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(4)}"


def build_worker_prompt(
    user_prompt: str,
    execution_mode: str,
    allowed_paths: Sequence[str],
    subagents_allowed: bool = False,
    dangerous_permissions_allowed: bool = False,
    teamwork_allowed: bool = False,
) -> str:
    lines = [
        "Task:",
        user_prompt.strip(),
        "",
        "Execution contract:",
        "- Read and follow repository-local instructions before acting.",
        "- Do not push or perform any other remote write.",
        "- Do not commit, merge, or create pull requests.",
        "- Do not use git, gh, or glab to mutate repository or remote state.",
        "- Read repository source code and project-local instructions directly when needed for evidence.",
        "- You may use installed skills, MCP tools, Internet/web documentation, and external source code references when they materially improve verification.",
    ]
    if subagents_allowed:
        lines.extend(
            [
                "- You are the main AGY worker and may create at most 3 subagents for independent work items.",
                "- Your subagents must not delegate further or spawn nested agents.",
                "- Coordinate every subagent inside this shared worktree and the same allowed paths.",
                "- Report each subagent role, work item, and observable model or reasoning choice.",
            ]
        )
    else:
        lines.append(
            "- Do not spawn subagents or delegate further; complete this as one bounded worker."
        )
    if teamwork_allowed:
        lines.extend(
            [
                "- The /teamwork command is authorized for this Gemini worker run.",
                "- Use /teamwork only for independent, low-overlap work items; keep at most 3 internal teammates.",
                "- Do not allow teamwork participants to delegate further or work outside the shared allowed paths.",
                "- Report the teamwork roles, work items, and tests run as one combined worker result.",
            ]
        )
    if dangerous_permissions_allowed:
        lines.extend(
            [
                "- --dangerously-skip-permissions is authorized for this trusted local AGY run.",
                "- This only bypasses AGY permission prompts; Git and remote command guardrails still apply.",
                "- Do not treat this as permission to commit, push, rebase, merge, or edit outside scope.",
            ]
        )
    if execution_mode == "review":
        lines.extend(
            [
                "- Review only. Do not modify files or run write commands.",
                "- Return concrete findings with paths and evidence.",
                "- Report which evidence sources you used and separate repository evidence from external references.",
                "- Use installed skills selectively for review quality; do not run brainstorming or create process documentation.",
            ]
        )
    else:
        lines.extend(
            [
                "- Treat this as an already-approved bounded worker task, not a new product or design project.",
                "- Use installed skills selectively for TDD, systematic debugging, and verification.",
                "- Do not run brainstorming or restart requirements discovery.",
                "- Do not write a PRD, design spec, implementation plan, or process documentation unless the task explicitly requests that artifact.",
                "- Use test-driven development for behavior changes: reproduce the failure first, make the smallest fix, then run focused tests.",
                "- Edit only these allowed paths: " + ", ".join(allowed_paths),
                "- Report files changed and tests run. Do not claim completion when tests fail.",
            ]
        )
        if execution_mode == "direct":
            lines.append("- Make the smallest viable patch; do not produce planning documents or broad refactors.")
        else:
            lines.append("- Think through the steps briefly, but keep planning in the response and do not create planning files.")
    return "\n".join(lines) + "\n"


def _headless_permission_denial(stderr_text: str) -> tuple[str | None, str | None]:
    lowered = stderr_text.lower()
    if (
        "no output produced" not in lowered
        or "headless mode cannot prompt" not in lowered
        or "auto-denied" not in lowered
    ):
        return None, None
    match = re.search(r'required the "([^"]+)" permission', stderr_text)
    permission = match.group(1) if match else "unknown"
    message = "\n".join(
        [
            "AGY headless permission required.",
            f"Required permission: {permission}",
            "AGY exited without a final stdout response because headless mode auto-denied a tool permission.",
            "Add a targeted permissions.allow rule in AGY settings, or re-run an explicitly approved worker with --dangerously-skip-permissions when the task contract allows it.",
            "",
            "Original AGY stderr:",
            stderr_text.strip(),
            "",
        ]
    )
    return permission, message


def _skip_agy_permissions(config: WorkerConfig) -> bool:
    return config.skip_agy_permissions or config.dangerous_permissions_allowed


def _agy_permissions_mode(config: WorkerConfig) -> str:
    return "trusted_local" if _skip_agy_permissions(config) else "strict_prompts"


def _validate_worker_collaboration(config: WorkerConfig) -> None:
    if config.subagents_allowed and (
        not config.subagents_user_opt_in or not (config.subagents_reason or "").strip()
    ):
        raise UnsafeRepositoryState(
            "AGY subagents require user opt-in and a nonempty Codex reason"
        )
    if config.teamwork_allowed and (
        not config.teamwork_user_opt_in or not (config.teamwork_reason or "").strip()
    ):
        raise UnsafeRepositoryState(
            "AGY /teamwork requires user opt-in and a nonempty Codex reason"
        )


def _run_with_optional_fallback(
    *,
    paths: RunPaths,
    config: WorkerConfig,
    capabilities: object,
    prompt: str,
    agy_mode: str,
    workspace: Path,
    baseline: object,
    selected_model: str,
    discovered_models: Sequence[str],
) -> tuple[
    RunResult,
    str,
    list[str],
    dict[str, object] | None,
    list[dict[str, object]],
    list[dict[str, str]],
]:
    guarded_env = create_command_guards(paths, workspace)

    def invoke(model: str) -> RunResult:
        command = build_agy_command(
            config.agy_bin,
            model,
            agy_mode,
            prompt,
            config.print_timeout_seconds,
            add_dirs=[str(workspace)],
            effort=config.effort if bool(getattr(capabilities, "has_effort")) else None,
            sandbox=config.agy_sandbox_enabled
            and bool(getattr(capabilities, "has_sandbox")),
            dangerously_skip_permissions=_skip_agy_permissions(config),
        )
        return run_agy(
            command,
            paths,
            config.timeout_seconds,
            cwd=workspace,
            env=guarded_env,
        )

    attempts: list[dict[str, object]] = []
    skipped: list[dict[str, str]] = []
    models = list(discovered_models)
    attempted: set[str] = set()
    current_model = selected_model
    while True:
        attempt_started_at = _now()
        result = invoke(current_model)
        attempt_finished_at = _now()
        attempted.add(current_model)
        workspace_changed = bool(changes_since(baseline, workspace))
        stderr_text = paths.stderr.read_text(encoding="utf-8", errors="replace")
        lowered = stderr_text.lower()
        denied_permission, permission_stdout = _headless_permission_denial(stderr_text)
        if result.empty_stdout and permission_stdout:
            paths.stdout.write_text(permission_stdout, encoding="utf-8")
            result = replace(result, empty_stdout=False)
        if result.timed_out:
            classification = "timeout"
        elif result.interrupted:
            classification = "interrupted"
        elif "codex-agy-worker guard violation" in lowered:
            classification = "guard_violation"
        elif denied_permission is not None:
            classification = "headless_permission_denied"
        elif "quota" in lowered or "limit reached" in lowered:
            classification = "quota"
        elif result.empty_stdout and result.exit_code == 0:
            classification = "empty_stdout"
        elif result.exit_code != 0:
            classification = "nonzero"
        else:
            classification = "completed"
        attempt: dict[str, object] = {
            "model": current_model,
            "started_at": attempt_started_at,
            "finished_at": attempt_finished_at,
            "exit_code": result.exit_code,
            "timed_out": result.timed_out,
            "interrupted": result.interrupted,
            "empty_stdout": result.empty_stdout,
            "duration_seconds": result.duration_seconds,
            "classification": classification,
            "workspace_changed": workspace_changed,
            "stdout_path": str(paths.stdout),
            "stderr_path": str(paths.stderr),
        }
        if denied_permission is not None:
            attempt["required_permission"] = denied_permission
        attempts.append(attempt)
        attempt_number = len(attempts)
        archived_stdout = paths.root / f"stdout.attempt-{attempt_number}.txt"
        archived_stderr = paths.root / f"stderr.attempt-{attempt_number}.txt"
        shutil.copyfile(paths.stdout, archived_stdout)
        shutil.copyfile(paths.stderr, archived_stderr)
        attempt["stdout_path"] = str(archived_stdout)
        attempt["stderr_path"] = str(archived_stderr)
        retryable = (
            result.exit_code != 0
            and not result.timed_out
            and not result.interrupted
            and not workspace_changed
            and classification not in {"guard_violation", "headless_permission_denied"}
        )
        if not retryable:
            break
        refreshed = discover_models(config.agy_bin)
        models = refreshed
        if classification == "quota" and model_kind(current_model) in {"opus", "sonnet"}:
            for model in refreshed:
                if model_kind(model) in {"opus", "sonnet"} and model not in attempted:
                    item = {"model": model, "reason": "shared_quota_exhausted"}
                    if item not in skipped:
                        skipped.append(item)
        candidates = [
            model
            for model in fallback_candidates(refreshed, current_model)
            if model not in attempted
        ]
        if not candidates:
            break
        current_model = candidates[0]
    selected_model = current_model
    fallback = None
    if len(attempts) > 1:
        fallback = {
            "from": attempts[0]["model"],
            "to": attempts[-1]["model"],
            "reason": "nonzero_exit_before_workspace_change",
            "first_exit_code": attempts[0]["exit_code"],
            "first_stdout_path": attempts[0]["stdout_path"],
            "first_stderr_path": attempts[0]["stderr_path"],
        }
    return result, selected_model, models, fallback, attempts, skipped


def _start(
    repo_path: Path,
    prompt: str,
    config: WorkerConfig,
    execution_mode: str,
    allowed_paths: Sequence[str] = (),
) -> Path:
    if execution_mode == "direct" and config.subagents_allowed:
        raise UnsafeRepositoryState(
            "AGY subagents are allowed only for review or isolated execution"
        )
    if execution_mode == "direct" and config.teamwork_allowed:
        raise UnsafeRepositoryState(
            "AGY /teamwork is allowed only for review or isolated execution"
        )
    _validate_worker_collaboration(config)
    baseline = capture_baseline(repo_path)
    normalized_allowed = (
        normalize_allowed_paths(baseline.repo, allowed_paths)
        if execution_mode == "direct"
        else []
    )
    dirty_targets = [
        path
        for path in baseline.dirty_paths
        if path_is_allowed(path, normalized_allowed)
    ]
    if dirty_targets:
        raise UnsafeRepositoryState(
            "Allowed target is already modified: " + ", ".join(dirty_targets)
        )

    capabilities = probe_capabilities(config.agy_bin)
    if not all(
        (
            capabilities.has_print,
            capabilities.has_print_timeout,
            capabilities.has_model,
            capabilities.has_mode,
        )
    ):
        raise RuntimeError("Installed AGY lacks required non-interactive capabilities")
    models = discover_models(config.agy_bin)
    selection_class = "normal" if config.subagents_allowed else config.task_class
    model = select_model(models, selection_class, config.requested_model)
    if config.teamwork_allowed and model_kind(model) not in {"gemini_pro", "gemini_flash"}:
        raise UnsafeRepositoryState("AGY /teamwork requires a Gemini High model")
    paths = RunPaths.create(baseline.git_common_dir, _run_id())
    delegated_prompt = build_worker_prompt(
        prompt,
        execution_mode,
        normalized_allowed,
        config.subagents_allowed,
        _skip_agy_permissions(config),
        config.teamwork_allowed,
    )
    paths.prompt.write_text(delegated_prompt, encoding="utf-8")
    manifest: dict[str, object] = {
        "schema_version": 2,
        "run_id": paths.root.name,
        "status": "running",
        "execution_mode": execution_mode,
        "repository": str(baseline.repo),
        "git_common_dir": str(baseline.git_common_dir),
        "target_branch": baseline.branch,
        "starting_commit": baseline.commit,
        "allowed_paths": normalized_allowed,
        "selected_model": model,
        "requested_model": config.requested_model,
        "effort": config.effort if bool(getattr(capabilities, "has_effort")) else None,
        "effort_enabled": bool(getattr(capabilities, "has_effort")),
        "discovered_models": models,
        "fallback": None,
        "attempts": [],
        "skipped_models": [],
        "prompt_sha256": hashlib.sha256(delegated_prompt.encode()).hexdigest(),
        "user_prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "prompt_path": str(paths.prompt),
        "stdout_path": str(paths.stdout),
        "stderr_path": str(paths.stderr),
        "started_at": _now(),
        "committed": False,
        "integrated": False,
        "cleaned_up": False,
        "skip_agy_permissions": _skip_agy_permissions(config),
        "agy_permissions_mode": _agy_permissions_mode(config),
        "agy_sandbox_enabled": config.agy_sandbox_enabled
        and bool(getattr(capabilities, "has_sandbox")),
        "subagents_user_opt_in": config.subagents_user_opt_in,
        "subagents_allowed": config.subagents_allowed,
        "subagents_max": 3 if config.subagents_allowed else 0,
        "subagents_reason": config.subagents_reason,
        "dangerous_permissions_user_opt_in": config.dangerous_permissions_user_opt_in,
        "dangerous_permissions_allowed": _skip_agy_permissions(config),
        "dangerous_permissions_reason": config.dangerous_permissions_reason,
        "teamwork_user_opt_in": config.teamwork_user_opt_in,
        "teamwork_allowed": config.teamwork_allowed,
        "teamwork_reason": config.teamwork_reason,
    }
    write_manifest(paths.manifest, manifest)
    agy_mode = "plan" if execution_mode == "review" else "accept-edits"
    try:
        result, model, models, fallback, attempts, skipped = _run_with_optional_fallback(
            paths=paths,
            config=config,
            capabilities=capabilities,
            prompt=delegated_prompt,
            agy_mode=agy_mode,
            workspace=baseline.repo,
            baseline=baseline,
            selected_model=model,
            discovered_models=models,
        )
    except Exception as exc:
        manifest.update(
            {
                "status": "failed",
                "finished_at": _now(),
                "error": {"type": type(exc).__name__, "message": str(exc)},
            }
        )
        write_manifest(paths.manifest, manifest)
        raise
    changed = changes_since(baseline)
    violations = (
        scope_violations(changed, normalized_allowed)
        if execution_mode == "direct"
        else changed
    )
    failed = (
        result.exit_code != 0
        or result.timed_out
        or result.empty_stdout
        or (
            bool(attempts)
            and attempts[-1].get("classification") == "headless_permission_denied"
        )
    )
    if failed:
        status = "failed"
    elif violations:
        status = "unsafe"
    elif execution_mode == "review":
        status = "completed"
    else:
        status = "needs_verification"
    manifest.update(
        {
            "status": status,
            "finished_at": _now(),
            "exit_code": result.exit_code,
            "timed_out": result.timed_out,
            "interrupted": result.interrupted,
            "empty_stdout": result.empty_stdout,
            "duration_seconds": result.duration_seconds,
            "termination_reason": result.termination_reason,
            "selected_model": model,
            "effort": config.effort if bool(getattr(capabilities, "has_effort")) else None,
            "discovered_models": models,
            "fallback": fallback,
            "attempts": attempts,
            "skipped_models": skipped,
            "changed_paths": changed,
            "scope_violations": violations,
        }
    )
    write_manifest(paths.manifest, manifest)
    return paths.manifest


def start_review(repo: Path, prompt: str, config: WorkerConfig) -> Path:
    return _start(repo, prompt, config, "review")


def start_direct(
    repo: Path,
    allowed_paths: Sequence[str],
    prompt: str,
    config: WorkerConfig,
) -> Path:
    return _start(repo, prompt, config, "direct", allowed_paths)


def _load_manifest(repo: Path, run_id: str) -> tuple[Path, dict[str, object]]:
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", run_id) is None:
        raise InvalidRunId(f"Invalid run ID: {run_id}")
    baseline = capture_baseline(repo)
    path = (
        baseline.git_common_dir
        / "codex-agy-worker"
        / "runs"
        / run_id
        / "manifest.json"
    )
    return path, json.loads(path.read_text(encoding="utf-8"))


def start_isolated(
    repo_path: Path,
    allowed_paths: Sequence[str],
    prompt: str,
    config: WorkerConfig,
) -> Path:
    _validate_worker_collaboration(config)
    if config.dangerous_permissions_allowed and (
        not config.dangerous_permissions_user_opt_in
        or not (config.dangerous_permissions_reason or "").strip()
    ):
        raise UnsafeRepositoryState(
            "--dangerously-skip-permissions requires user opt-in and a nonempty Codex reason"
        )
    target = capture_baseline(repo_path)
    if not target.branch:
        raise UnsafeRepositoryState("Isolated implementation requires a named target branch")
    normalized_allowed = normalize_allowed_paths(target.repo, allowed_paths)
    dirty_targets = [
        path
        for path in target.dirty_paths
        if path_is_allowed(path, normalized_allowed)
    ]
    if dirty_targets:
        raise UnsafeRepositoryState(
            "Allowed target is already modified: " + ", ".join(dirty_targets)
        )
    capabilities = probe_capabilities(config.agy_bin)
    if not all(
        (
            capabilities.has_print,
            capabilities.has_print_timeout,
            capabilities.has_model,
            capabilities.has_mode,
        )
    ):
        raise RuntimeError("Installed AGY lacks required non-interactive capabilities")
    models = discover_models(config.agy_bin)
    selection_class = "normal" if config.subagents_allowed else config.task_class
    model = select_model(models, selection_class, config.requested_model)
    if config.teamwork_allowed and model_kind(model) not in {"gemini_pro", "gemini_flash"}:
        raise UnsafeRepositoryState("AGY /teamwork requires a Gemini High model")
    paths = RunPaths.create(target.git_common_dir, _run_id())
    run_id = paths.root.name
    worker_branch = f"codex/agy/worker-{run_id}"
    root = (
        config.worktree_root.resolve()
        if config.worktree_root is not None
        else Path(tempfile.gettempdir())
        / "codex-agy-worker"
        / hashlib.sha256(str(target.git_common_dir).encode()).hexdigest()[:12]
    )
    worker = root / run_id
    worker.parent.mkdir(parents=True, exist_ok=True)
    git(
        target.repo,
        "worktree",
        "add",
        "-b",
        worker_branch,
        str(worker),
        target.commit,
    )
    worker_baseline = capture_baseline(worker)
    delegated_prompt = build_worker_prompt(
        prompt,
        "isolated",
        normalized_allowed,
        config.subagents_allowed,
        _skip_agy_permissions(config),
        config.teamwork_allowed,
    )
    paths.prompt.write_text(delegated_prompt, encoding="utf-8")
    manifest: dict[str, object] = {
        "schema_version": 2,
        "run_id": run_id,
        "status": "running",
        "execution_mode": "isolated",
        "repository": str(target.repo),
        "target_worktree": str(target.repo),
        "worker_worktree": str(worker),
        "git_common_dir": str(target.git_common_dir),
        "target_branch": target.branch,
        "worker_branch": worker_branch,
        "starting_commit": target.commit,
        "target_dirty_paths": list(target.dirty_paths),
        "target_dirty_hashes": target.path_hashes,
        "allowed_paths": normalized_allowed,
        "selected_model": model,
        "requested_model": config.requested_model,
        "effort": config.effort if bool(getattr(capabilities, "has_effort")) else None,
        "effort_enabled": bool(getattr(capabilities, "has_effort")),
        "discovered_models": models,
        "fallback": None,
        "attempts": [],
        "skipped_models": [],
        "prompt_sha256": hashlib.sha256(delegated_prompt.encode()).hexdigest(),
        "user_prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "prompt_path": str(paths.prompt),
        "stdout_path": str(paths.stdout),
        "stderr_path": str(paths.stderr),
        "started_at": _now(),
        "committed": False,
        "integrated": False,
        "cleaned_up": False,
        "verification": None,
        "skip_agy_permissions": _skip_agy_permissions(config),
        "agy_permissions_mode": _agy_permissions_mode(config),
        "agy_sandbox_enabled": config.agy_sandbox_enabled
        and bool(getattr(capabilities, "has_sandbox")),
        "subagents_user_opt_in": config.subagents_user_opt_in,
        "subagents_allowed": config.subagents_allowed,
        "subagents_max": 3 if config.subagents_allowed else 0,
        "subagents_reason": config.subagents_reason,
        "dangerous_permissions_user_opt_in": config.dangerous_permissions_user_opt_in,
        "dangerous_permissions_allowed": _skip_agy_permissions(config),
        "dangerous_permissions_reason": config.dangerous_permissions_reason,
        "teamwork_user_opt_in": config.teamwork_user_opt_in,
        "teamwork_allowed": config.teamwork_allowed,
        "teamwork_reason": config.teamwork_reason,
    }
    write_manifest(paths.manifest, manifest)
    try:
        result, model, models, fallback, attempts, skipped = _run_with_optional_fallback(
            paths=paths,
            config=config,
            capabilities=capabilities,
            prompt=delegated_prompt,
            agy_mode="accept-edits",
            workspace=worker,
            baseline=worker_baseline,
            selected_model=model,
            discovered_models=models,
        )
    except Exception as exc:
        manifest.update(
            {
                "status": "failed",
                "finished_at": _now(),
                "error": {"type": type(exc).__name__, "message": str(exc)},
            }
        )
        write_manifest(paths.manifest, manifest)
        raise
    changed = changes_since(worker_baseline, worker)
    violations = scope_violations(changed, normalized_allowed)
    failed = (
        result.exit_code != 0
        or result.timed_out
        or result.empty_stdout
        or (
            bool(attempts)
            and attempts[-1].get("classification") == "headless_permission_denied"
        )
    )
    status = "failed" if failed else "unsafe" if violations else "needs_verification"
    manifest.update(
        {
            "status": status,
            "finished_at": _now(),
            "exit_code": result.exit_code,
            "timed_out": result.timed_out,
            "interrupted": result.interrupted,
            "empty_stdout": result.empty_stdout,
            "duration_seconds": result.duration_seconds,
            "termination_reason": result.termination_reason,
            "selected_model": model,
            "effort": config.effort if bool(getattr(capabilities, "has_effort")) else None,
            "discovered_models": models,
            "fallback": fallback,
            "attempts": attempts,
            "skipped_models": skipped,
            "changed_paths": changed,
            "scope_violations": violations,
        }
    )
    write_manifest(paths.manifest, manifest)
    return paths.manifest


def record_verification(
    repo: Path, run_id: str, commands: Sequence[str], passed: bool
) -> None:
    manifest_path, manifest = _load_manifest(repo, run_id)
    if manifest.get("execution_mode") != "isolated":
        raise VerificationRequired("Verification recording is only for isolated runs")
    if manifest.get("status") != "needs_verification" or not passed or not commands:
        raise VerificationRequired("A passing independent verification is required")
    worker = Path(str(manifest["worker_worktree"]))
    manifest["verification"] = {
        "passed": True,
        "commands": list(commands),
        "diff_fingerprint": diff_fingerprint(worker),
        "recorded_at": _now(),
    }
    manifest["status"] = "verified"
    write_manifest(manifest_path, manifest)


def integrate(repo: Path, run_id: str, commit_message: str) -> None:
    manifest_path, manifest = _load_manifest(repo, run_id)
    verification = manifest.get("verification")
    if manifest.get("status") != "verified" or not isinstance(verification, dict):
        raise VerificationRequired("Run has not passed independent verification")
    target = resolve_repo(Path(str(manifest["target_worktree"])))
    worker = Path(str(manifest["worker_worktree"]))
    target_ref = git(
        target, "rev-parse", f"refs/heads/{manifest['target_branch']}"
    ).strip()
    if target_ref != manifest["starting_commit"]:
        raise TargetMoved("Target branch moved after the worker was created")
    current_target = capture_baseline(target)
    if current_target.branch != manifest["target_branch"]:
        raise TargetMoved("Target worktree is no longer on the recorded branch")
    if (
        list(current_target.dirty_paths) != manifest.get("target_dirty_paths")
        or current_target.path_hashes != manifest.get("target_dirty_hashes")
    ):
        raise TargetMoved("Target worktree changed after the worker was created")
    changed = current_dirty_paths(worker)
    violations = scope_violations(changed, list(manifest["allowed_paths"]))
    if violations:
        raise UnsafeRepositoryState(
            "Worker contains out-of-scope changes: " + ", ".join(violations)
        )
    if not changed:
        raise UnsafeRepositoryState("Worker contains no changes to integrate")
    if diff_fingerprint(worker) != verification.get("diff_fingerprint"):
        raise VerificationRequired("Worker diff changed after verification")
    git(worker, "add", "-A", "--", *list(manifest["allowed_paths"]))
    if diff_fingerprint(worker) != verification.get("diff_fingerprint"):
        raise VerificationRequired("Worker diff changed while preparing the commit")
    git(worker, "commit", "-m", commit_message)
    worker_commit = git(worker, "rev-parse", "HEAD").strip()
    git(target, "merge", "--ff-only", str(manifest["worker_branch"]))
    manifest.update(
        {
            "status": "integrated",
            "committed": True,
            "integrated": True,
            "worker_commit": worker_commit,
            "commit_message": commit_message,
            "integrated_at": _now(),
        }
    )
    write_manifest(manifest_path, manifest)


def cleanup(repo: Path, run_id: str, force_failed: bool = False) -> None:
    manifest_path, manifest = _load_manifest(repo, run_id)
    integrated = bool(manifest.get("integrated"))
    if not integrated and not force_failed:
        raise UnsafeRepositoryState("Only integrated runs may be cleaned up automatically")
    target = resolve_repo(Path(str(manifest["target_worktree"])))
    worker_path = Path(str(manifest["worker_worktree"])).resolve()
    worker_branch = str(manifest["worker_branch"])
    if worker_path in worktree_paths(target):
        remove_args = ["worktree", "remove"]
        if force_failed and not integrated:
            remove_args.append("--force")
        git(target, *remove_args, str(worker_path))
    if branch_exists(target, worker_branch):
        git(target, "branch", "-d" if integrated else "-D", worker_branch)
    manifest.update(
        {
            "status": "completed" if integrated else "abandoned",
            "cleaned_up": True,
            "cleaned_up_at": _now(),
        }
    )
    write_manifest(manifest_path, manifest)
