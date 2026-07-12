#!/usr/bin/env python3
"""Command-line entry point for supervised AGY worker runs."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from agy_worker_lib.models import discover_models, probe_capabilities


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agy-worker")
    parser.add_argument("--agy-bin", default="agy")
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor")
    doctor.add_argument("--repo", default=".")
    doctor.add_argument("--json", action="store_true")
    models = subparsers.add_parser("models")
    models.add_argument("--json", action="store_true")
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
    models = discover_models(args.agy_bin)
    if args.json:
        print(json.dumps(models, indent=2))
    else:
        print("\n".join(models))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
