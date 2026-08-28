"""Discover AGY capabilities and select a live model."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Sequence

from .process import sanitized_environment


class AgyDiscoveryError(RuntimeError):
    """Raised when the installed AGY CLI cannot be inspected."""


class ModelSelectionError(RuntimeError):
    """Raised when no permitted model can satisfy the request."""


def is_approved_model(model: str) -> bool:
    return model_kind(model) is not None


def model_kind(model: str) -> str | None:
    lowered = model.lower()
    if "opus" in lowered and (_has_label(model, "thinking") or lowered.startswith("claude-opus-")):
        return "opus"
    if "sonnet" in lowered and (
        _has_label(model, "thinking") or lowered.startswith("claude-sonnet-")
    ):
        return "sonnet"
    if "gemini" in lowered and "pro" in lowered and _has_label(model, "high"):
        return "gemini_pro"
    if "gemini" in lowered and "flash" in lowered and _has_label(model, "high"):
        return "gemini_flash"
    return None


def _has_label(model: str, label: str) -> bool:
    return (
        re.search(rf"(?:\(|\b){re.escape(label)}(?:\)|\b)", model, re.IGNORECASE)
        is not None
    )


_MODEL_ID_RE = re.compile(r"^(?:gemini|claude|gpt)[-_]", re.IGNORECASE)


def _parse_model_line(line: str) -> str | None:
    stripped = line.strip()
    if not stripped:
        return None
    lowered = stripped.lower()
    if lowered.startswith(("fetching ", "available models", "model id", "model\t")):
        return None
    first = stripped.split(maxsplit=1)[0]
    if _MODEL_ID_RE.match(first):
        return first
    return stripped


def fallback_candidates(models: Sequence[str], selected: str) -> list[str]:
    available = [model.strip() for model in models if model.strip()]
    kind = model_kind(selected)
    desired = {
        "opus": ("gemini_pro", "gemini_flash"),
        "sonnet": ("gemini_pro", "gemini_flash"),
        "gemini_pro": ("gemini_flash",),
        "gemini_flash": (),
    }.get(kind, ())
    return [
        model
        for wanted in desired
        for model in available
        if model != selected and model_kind(model) == wanted
    ]


@dataclass(frozen=True)
class CapabilitySet:
    version: str
    has_print: bool
    has_print_timeout: bool
    has_model: bool
    has_mode: bool
    has_sandbox: bool
    has_effort: bool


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
    models: list[str] = []
    for line in _capture([agy_bin, "models"]).splitlines():
        parsed = _parse_model_line(line)
        if parsed is not None:
            models.append(parsed)
    return models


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
        has_effort="--effort" in help_text,
    )


def select_model(
    models: Sequence[str], task_class: str, requested: str | None = None
) -> str:
    available = [model.strip() for model in models if model.strip()]
    if requested:
        if requested not in available:
            raise ModelSelectionError(f"Requested model is unavailable: {requested}")
        if not is_approved_model(requested):
            raise ModelSelectionError("Requested model must be Thinking or High")
        return requested

    eligible = [m for m in available if is_approved_model(m)]
    if task_class in {"small", "normal"}:
        preferred = [m for m in eligible if model_kind(m) == "gemini_flash"]
    elif task_class == "complex":
        opus = [m for m in eligible if model_kind(m) == "opus"]
        pro = [m for m in eligible if model_kind(m) == "gemini_pro"]
        flash = [m for m in eligible if model_kind(m) == "gemini_flash"]
        preferred = opus + pro + flash
    else:
        raise ModelSelectionError(f"Unknown task class: {task_class}")
    if preferred:
        return preferred[0]
    raise ModelSelectionError(
        f"No approved High or Thinking model is available for task class: {task_class}"
    )
