"""Bounded subprocess execution for AGY."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from .state import RunPaths


@dataclass(frozen=True)
class RunResult:
    exit_code: int
    timed_out: bool
    interrupted: bool
    empty_stdout: bool
    duration_seconds: float
    stdout_path: str
    stderr_path: str
    termination_reason: str | None


def _terminate_group(process: subprocess.Popen[bytes], grace_seconds: float = 1.0) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def run_agy(
    command: Sequence[str],
    paths: RunPaths,
    timeout_seconds: float,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> RunResult:
    started = time.monotonic()
    timed_out = False
    interrupted = False
    reason = None
    paths.stdout.parent.mkdir(parents=True, exist_ok=True)
    with paths.stdout.open("wb") as stdout, paths.stderr.open("wb") as stderr:
        process = subprocess.Popen(
            list(command),
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
            cwd=cwd,
            env=dict(env) if env is not None else None,
        )
        try:
            process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            reason = "timeout"
            _terminate_group(process)
        except KeyboardInterrupt:
            interrupted = True
            reason = "interrupted"
            _terminate_group(process)
    duration = time.monotonic() - started
    return RunResult(
        exit_code=process.returncode,
        timed_out=timed_out,
        interrupted=interrupted,
        empty_stdout=paths.stdout.stat().st_size == 0,
        duration_seconds=duration,
        stdout_path=str(paths.stdout),
        stderr_path=str(paths.stderr),
        termination_reason=reason,
    )


def format_duration(seconds: float) -> str:
    rounded = max(1, int(seconds))
    if rounded % 60 == 0:
        return f"{rounded // 60}m"
    return f"{rounded}s"


def build_agy_command(
    agy_bin: str,
    model: str,
    mode: str,
    prompt: str,
    print_timeout_seconds: float,
    add_dirs: Sequence[str] = (),
    sandbox: bool = True,
) -> list[str]:
    command = [agy_bin, "--model", model, "--mode", mode]
    if sandbox:
        command.append("--sandbox")
    for path in add_dirs:
        command.extend(["--add-dir", path])
    command.extend(
        ["--print", prompt, "--print-timeout", format_duration(print_timeout_seconds)]
    )
    return command


def create_command_guards(paths: RunPaths) -> dict[str, str]:
    real_git = shutil.which("git")
    if real_git is None:
        raise RuntimeError("git was not found on PATH")
    guard_bin = paths.root / "guard-bin"
    guard_bin.mkdir(mode=0o700)
    guard = guard_bin / "command-guard.py"
    guard.write_text(
        """#!/usr/bin/env python3
import os
import sys

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
if name in {"gh", "glab"}:
    print(f"{name} blocked by codex-agy-worker: remote operations are disabled", file=sys.stderr)
    raise SystemExit(97)

safe = {"status", "diff", "log", "show", "grep", "ls-files", "rev-parse", "describe", "blame", "cat-file", "merge-base"}
i = 0
subcommand = None
while i < len(args):
    arg = args[i]
    if arg in {"--version", "--help", "-h"}:
        os.execv(os.environ["AGY_WORKER_REAL_GIT"], [os.environ["AGY_WORKER_REAL_GIT"], *args])
    if arg in {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}:
        i += 2
        continue
    if arg.startswith(("--git-dir=", "--work-tree=", "--namespace=", "--config-env=")):
        i += 1
        continue
    if arg == "--":
        i += 1
        continue
    if arg.startswith("-"):
        i += 1
        continue
    subcommand = arg
    break
if subcommand not in safe:
    print(f"git {subcommand or '<unknown>'} blocked by codex-agy-worker read-only Git guard", file=sys.stderr)
    raise SystemExit(97)
os.execv(os.environ["AGY_WORKER_REAL_GIT"], [os.environ["AGY_WORKER_REAL_GIT"], *args])
""",
        encoding="utf-8",
    )
    guard.chmod(0o700)
    for name in ("git", "gh", "glab"):
        (guard_bin / name).symlink_to(guard.name)
    env = os.environ.copy()
    env.update(
        {
            "AGY_WORKER_REAL_GIT": real_git,
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": str(guard_bin) + os.pathsep + env.get("PATH", ""),
        }
    )
    return env
