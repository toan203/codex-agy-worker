"""Discover AGY capabilities and select a live model."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Sequence

from .process import sanitized_environment


class AgyDiscoveryError(RuntimeError):
    """Raised when the installed AGY CLI cannot be inspected."""


class ModelSelectionError(RuntimeError):
    """Raised when no permitted model can satisfy the request."""


@dataclass(frozen=True)
class CapabilitySet:
    version: str
    has_print: bool
    has_print_timeout: bool
    has_model: bool
    has_mode: bool
    has_sandbox: bool


def _capture(command: Sequence[str], include_stderr: bool = False) -> str:
    try:
        completed = subprocess.run(
            list(command),
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
            env=sanitized_environment(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AgyDiscoveryError(f"AGY discovery failed: {exc}") from exc
    if include_stderr:
        return completed.stdout + completed.stderr
    return completed.stdout


def discover_models(agy_bin: str) -> list[str]:
    return [line.strip() for line in _capture([agy_bin, "models"]).splitlines() if line.strip()]


def probe_capabilities(agy_bin: str) -> CapabilitySet:
    version = _capture([agy_bin, "--version"]).strip()
    help_text = _capture([agy_bin, "--help"], include_stderr=True)
    return CapabilitySet(
        version=version,
        has_print="--print" in help_text,
        has_print_timeout="--print-timeout" in help_text,
        has_model="--model" in help_text,
        has_mode="--mode" in help_text,
        has_sandbox="--sandbox" in help_text,
    )


def select_model(
    models: Sequence[str], task_class: str, requested: str | None = None
) -> str:
    available = [model.strip() for model in models if model.strip()]
    if requested:
        if requested not in available:
            raise ModelSelectionError(f"Requested model is unavailable: {requested}")
        return requested

    eligible = [m for m in available if "(High)" in m or "(Thinking)" in m]
    if task_class == "small":
        preferred = [m for m in eligible if "Flash" in m and "(High)" in m]
    elif task_class == "normal":
        sonnet = [m for m in eligible if "Sonnet" in m and "(Thinking)" in m]
        pro = [m for m in eligible if "Pro" in m and "(High)" in m]
        preferred = sonnet + pro
    elif task_class == "complex":
        preferred = [m for m in eligible if "Opus" in m and "(Thinking)" in m]
    else:
        raise ModelSelectionError(f"Unknown task class: {task_class}")
    if preferred:
        return preferred[0]
    if eligible:
        return eligible[0]
    raise ModelSelectionError("No High or Thinking AGY model is available")
