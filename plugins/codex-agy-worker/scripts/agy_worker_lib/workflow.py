"""Review and implementation workflows supervised by Codex."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .gitops import (
    capture_baseline,
    changes_since,
    normalize_allowed_paths,
    scope_violations,
)
from .models import discover_models, probe_capabilities, select_model
from .process import build_agy_command, run_agy
from .state import RunPaths, write_manifest


class UnsafeRepositoryState(RuntimeError):
    """Raised when delegation could overwrite or misattribute user work."""


@dataclass(frozen=True)
class WorkerConfig:
    agy_bin: str = "agy"
    task_class: str = "normal"
    requested_model: str | None = None
    timeout_seconds: float = 600
    print_timeout_seconds: float = 540


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(4)}"


def _start(
    repo_path: Path,
    prompt: str,
    config: WorkerConfig,
    execution_mode: str,
    allowed_paths: Sequence[str] = (),
) -> Path:
    baseline = capture_baseline(repo_path)
    normalized_allowed = (
        normalize_allowed_paths(baseline.repo, allowed_paths)
        if execution_mode == "direct"
        else []
    )
    dirty_targets = [
        path
        for path in baseline.dirty_paths
        if any(path == root or path.startswith(root.rstrip("/") + "/") for root in normalized_allowed)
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
    model = select_model(models, config.task_class, config.requested_model)
    paths = RunPaths.create(baseline.git_common_dir, _run_id())
    paths.prompt.write_text(prompt, encoding="utf-8")
    manifest: dict[str, object] = {
        "schema_version": 1,
        "run_id": paths.root.name,
        "status": "running",
        "execution_mode": execution_mode,
        "repository": str(baseline.repo),
        "git_common_dir": str(baseline.git_common_dir),
        "target_branch": baseline.branch,
        "starting_commit": baseline.commit,
        "allowed_paths": normalized_allowed,
        "selected_model": model,
        "discovered_models": models,
        "fallback": None,
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "prompt_path": str(paths.prompt),
        "stdout_path": str(paths.stdout),
        "stderr_path": str(paths.stderr),
        "started_at": _now(),
        "committed": False,
        "integrated": False,
        "cleaned_up": False,
    }
    write_manifest(paths.manifest, manifest)
    agy_mode = "plan" if execution_mode == "review" else "accept-edits"
    command = build_agy_command(
        config.agy_bin,
        model,
        agy_mode,
        prompt,
        config.print_timeout_seconds,
        sandbox=capabilities.has_sandbox,
    )
    result = run_agy(command, paths, config.timeout_seconds, cwd=baseline.repo)
    changed = changes_since(baseline)
    violations = (
        scope_violations(changed, normalized_allowed)
        if execution_mode == "direct"
        else changed
    )
    failed = result.exit_code != 0 or result.timed_out or result.empty_stdout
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
