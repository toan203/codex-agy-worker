"""Bounded subprocess execution for AGY."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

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
