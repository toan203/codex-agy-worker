#!/usr/bin/env python3
"""Command-line entry point for supervised AGY worker runs."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from agy_worker_lib.gitops import capture_baseline
from agy_worker_lib.models import discover_models, probe_capabilities
from agy_worker_lib.workflow import (
    WorkerConfig,
    cleanup,
    integrate,
    record_verification,
    start_direct,
    start_isolated,
    start_review,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agy-worker")
    parser.add_argument("--agy-bin", default="agy")
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor")
    doctor.add_argument("--repo", default=".")
    doctor.add_argument("--json", action="store_true")
    models = subparsers.add_parser("models")
    models.add_argument("--json", action="store_true")
    start = subparsers.add_parser("start")
    start.add_argument("--repo", default=".")
    start.add_argument("--execution", choices=("review", "direct", "isolated"), required=True)
    start.add_argument("--allow", action="append", default=[])
    start.add_argument("--prompt", required=True)
    start.add_argument("--task-class", choices=("small", "normal", "complex"), default="normal")
    start.add_argument("--model")
    start.add_argument("--effort", choices=("medium", "high"), default="high")
    start.add_argument("--timeout", type=float, default=600)
    start.add_argument("--print-timeout", type=float, default=540)
    start.add_argument("--worktree-root", type=Path)
    start.add_argument("--require-agy-permissions", action="store_true")
    start.add_argument("--agy-sandbox", action="store_true")
    start.add_argument("--subagents-user-opt-in", action="store_true")
    start.add_argument("--allow-subagents", action="store_true")
    start.add_argument("--subagents-reason")
    start.add_argument("--dangerous-permissions-user-opt-in", action="store_true")
    start.add_argument("--allow-dangerous-permissions", action="store_true")
    start.add_argument("--dangerous-permissions-reason")
    start.add_argument("--teamwork-user-opt-in", action="store_true")
    start.add_argument("--allow-teamwork", action="store_true")
    start.add_argument("--teamwork-reason")
    inspect = subparsers.add_parser("inspect")
    inspect.add_argument("run_id")
    inspect.add_argument("--repo", default=".")
    inspect.add_argument("--json", action="store_true")
    inspect.add_argument("--show-output", action="store_true")
    verify = subparsers.add_parser("verify")
    verify.add_argument("run_id")
    verify.add_argument("--repo", default=".")
    verify.add_argument("--passed", action="store_true")
    verify.add_argument("--command", dest="verification_commands", action="append", default=[])
    integrate_parser = subparsers.add_parser("integrate")
    integrate_parser.add_argument("run_id")
    integrate_parser.add_argument("--repo", default=".")
    integrate_parser.add_argument("--message", required=True)
    cleanup_parser = subparsers.add_parser("cleanup")
    cleanup_parser.add_argument("run_id")
    cleanup_parser.add_argument("--repo", default=".")
    cleanup_parser.add_argument("--force-failed", action="store_true")
    return parser


def _doctor(args: argparse.Namespace) -> int:
    capabilities = probe_capabilities(args.agy_bin)
    models = discover_models(args.agy_bin)
    repo = Path(args.repo).resolve()
    git_available = shutil.which("git") is not None
    if git_available:
        git_check = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
        )
        git_available = git_check.returncode == 0
    payload = {
        "agy_version": capabilities.version,
        "capabilities": {
            "print": capabilities.has_print,
            "print_timeout": capabilities.has_print_timeout,
            "model": capabilities.has_model,
            "mode": capabilities.has_mode,
            "sandbox": capabilities.has_sandbox,
            "effort": capabilities.has_effort,
        },
        "git_available": git_available,
        "models": models,
        "repository": str(repo),
    }
    required = (
        capabilities.has_print
        and capabilities.has_print_timeout
        and capabilities.has_model
        and capabilities.has_mode
        and git_available
    )
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"AGY {capabilities.version}; {len(models)} models; repository={repo}")
    return 0 if required else 1


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "doctor":
        return _doctor(args)
    if args.command == "models":
        models = discover_models(args.agy_bin)
        if args.json:
            print(json.dumps(models, indent=2))
        else:
            print("\n".join(models))
        return 0
    if args.command == "start":
        config = WorkerConfig(
            agy_bin=args.agy_bin,
            task_class=args.task_class,
            requested_model=args.model,
            effort=args.effort,
            timeout_seconds=args.timeout,
            print_timeout_seconds=args.print_timeout,
            worktree_root=args.worktree_root,
            skip_agy_permissions=not args.require_agy_permissions,
            agy_sandbox_enabled=args.agy_sandbox,
            subagents_user_opt_in=args.subagents_user_opt_in,
            subagents_allowed=args.allow_subagents,
            subagents_reason=args.subagents_reason,
            dangerous_permissions_user_opt_in=args.dangerous_permissions_user_opt_in,
            dangerous_permissions_allowed=args.allow_dangerous_permissions,
            dangerous_permissions_reason=args.dangerous_permissions_reason,
            teamwork_user_opt_in=args.teamwork_user_opt_in,
            teamwork_allowed=args.allow_teamwork,
            teamwork_reason=args.teamwork_reason,
        )
        if args.execution == "review":
            manifest = start_review(Path(args.repo), args.prompt, config)
        elif args.execution == "direct":
            manifest = start_direct(Path(args.repo), args.allow, args.prompt, config)
        else:
            manifest = start_isolated(Path(args.repo), args.allow, args.prompt, config)
        print(manifest)
        return 0
    if args.command == "verify":
        record_verification(
            Path(args.repo), args.run_id, args.verification_commands, args.passed
        )
        print(f"verified {args.run_id}")
        return 0
    if args.command == "integrate":
        integrate(Path(args.repo), args.run_id, args.message)
        print(f"integrated {args.run_id}")
        return 0
    if args.command == "cleanup":
        cleanup(Path(args.repo), args.run_id, force_failed=args.force_failed)
        print(f"cleaned {args.run_id}")
        return 0
    baseline = capture_baseline(Path(args.repo))
    manifest_path = (
        baseline.git_common_dir
        / "codex-agy-worker"
        / "runs"
        / args.run_id
        / "manifest.json"
    )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"run={payload['run_id']} status={payload['status']} model={payload['selected_model']}")
        print("changed=" + ",".join(payload.get("changed_paths", [])))
        print(f"stdout={payload['stdout_path']}")
        print(f"stderr={payload['stderr_path']}")
        if args.show_output:
            print(Path(payload["stdout_path"]).read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
