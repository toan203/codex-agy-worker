"""File-backed run state and atomic manifest writes."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class RunPaths:
    root: Path
    manifest: Path
    prompt: Path
    stdout: Path
    stderr: Path

    @classmethod
    def create(cls, git_common_dir: Path, run_id: str) -> "RunPaths":
        root = git_common_dir / "codex-agy-worker" / "runs" / run_id
        root.mkdir(parents=True, exist_ok=False)
        return cls(
            root=root,
            manifest=root / "manifest.json",
            prompt=root / "prompt.txt",
            stdout=root / "stdout.txt",
            stderr=root / "stderr.txt",
        )


def write_manifest(path: Path, data: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
