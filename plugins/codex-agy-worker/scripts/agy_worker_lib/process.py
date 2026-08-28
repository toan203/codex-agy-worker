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


SAFE_ENVIRONMENT_KEYS = {
    "HOME", "USER", "LOGNAME", "PATH", "SHELL", "TMPDIR", "LANG",
    "LC_ALL", "LC_CTYPE", "TERM", "NO_COLOR", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
}


def sanitized_environment() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key in SAFE_ENVIRONMENT_KEYS or key.startswith("FAKE_AGY_")
    }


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
    effort: str | None = None,
    sandbox: bool = False,
    dangerously_skip_permissions: bool = False,
) -> list[str]:
    command = [agy_bin, "--model", model]
    if effort is not None:
        command.extend(["--effort", effort])
    command.extend(["--mode", mode])
    if sandbox:
        command.append("--sandbox")
    if dangerously_skip_permissions:
        command.append("--dangerously-skip-permissions")
    for path in add_dirs:
        command.extend(["--add-dir", path])
    command.extend(
        ["--print", prompt, "--print-timeout", format_duration(print_timeout_seconds)]
    )
    return command


def create_command_guards(paths: RunPaths, workspace: Path) -> dict[str, str]:
    real_git = shutil.which("git")
    if real_git is None:
        raise RuntimeError("git was not found on PATH")
    guard_bin = paths.root / "guard-bin"
    guard_bin.mkdir(mode=0o700)
    guard = guard_bin / "command-guard.py"
    guard.write_text(
        "#!/usr/bin/env python3\nREAL_GIT = " + repr(real_git) + "\nWORKSPACE = "
        + repr(str(workspace.resolve())) + "\n" + """
import os
import sys

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
def reject(message):
    print(f"codex-agy-worker guard violation: blocked: {message}", file=sys.stderr)
    raise SystemExit(97)
if name in {"gh", "glab"}:
    reject(f"{name} remote operations are disabled")
if args in (["--version"], ["--help"], ["-h"]):
    os.execv(REAL_GIT, [REAL_GIT, *args])

safe = {"status", "diff", "log", "show", "grep", "ls-files", "rev-parse", "describe", "blame", "cat-file", "merge-base"}
i = 0
subcommand = None
subcommand_index = None
while i < len(args):
    arg = args[i]
    if arg in {"-c", "--config-env"}:
        reject(f"git {arg} config injection is disabled")
    if arg == "-C":
        if i + 1 >= len(args):
            reject("git -C is missing a directory")
        candidate = os.path.realpath(args[i + 1])
        if os.path.commonpath([WORKSPACE, candidate]) != WORKSPACE:
            reject("git -C directory is outside the worker workspace")
        i += 2
        continue
    if arg in {"--git-dir", "--work-tree", "--namespace"} or arg.startswith(
        ("--git-dir=", "--work-tree=", "--namespace=", "--config-env=")
    ):
        reject(f"git {arg} alternate repository state is disabled")
    if arg == "--":
        i += 1
        continue
    if arg.startswith("-"):
        i += 1
        continue
    subcommand = arg
    subcommand_index = i
    break
if subcommand not in safe:
    reject(f"git {subcommand or '<unknown>'} is not a read-only allowlisted command")
for arg in args:
    dangerous = (
        arg in {"--ext-diff", "--textconv", "--output", "--filters"}
        or arg.startswith("--output=")
        or arg.startswith("--filters=")
    )
    if subcommand == "grep":
        dangerous = dangerous or arg == "-O" or arg.startswith("-O") or arg == "--open-files-in-pager" or arg.startswith("--open-files-in-pager=")
    if dangerous:
        reject(f"git {subcommand} {arg} command execution or output hook is disabled")
os.environ["GIT_PAGER"] = "cat"
os.environ["PAGER"] = "cat"
os.environ.pop("GIT_EXTERNAL_DIFF", None)
safe_args = list(args)
if subcommand in {"diff", "log", "show"}:
    safe_args[subcommand_index + 1:subcommand_index + 1] = ["--no-ext-diff", "--no-textconv"]
elif subcommand == "grep":
    safe_args.insert(subcommand_index + 1, "--no-textconv")
os.execv(REAL_GIT, [REAL_GIT, "-c", "core.fsmonitor=false", *safe_args])
""",
        encoding="utf-8",
    )
    guard.chmod(0o700)
    for name in ("git", "gh", "glab"):
        (guard_bin / name).symlink_to(guard.name)
    env = sanitized_environment()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": str(guard_bin) + os.pathsep + env.get("PATH", ""),
        }
    )
    return env
