"""Safe Git inspection primitives for supervised worker runs."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


class GitOperationError(RuntimeError):
    """Raised when a required Git invariant cannot be established."""


class UnsupportedDirtyPath(GitOperationError):
    """Raised when Git reports a directory whose contents cannot be verified."""


@dataclass(frozen=True)
class GitBaseline:
    repo: Path
    git_common_dir: Path
    commit: str
    branch: str
    dirty_paths: tuple[str, ...]
    path_hashes: dict[str, str]


def git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True
    )
    if completed.returncode != 0:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise GitOperationError(f"git {' '.join(args)} failed: {message}")
    return completed.stdout


def resolve_repo(path: Path) -> Path:
    return Path(git(path.resolve(), "rev-parse", "--show-toplevel").strip()).resolve()


def _dirty_paths(repo: Path) -> set[str]:
    paths: set[str] = set()
    commands = (
        ("diff", "--name-only", "-z"),
        ("diff", "--cached", "--name-only", "-z"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    )
    for command in commands:
        paths.update(path for path in git(repo, *command).split("\0") if path)
    return paths


def current_dirty_paths(repo: Path) -> list[str]:
    return sorted(_dirty_paths(resolve_repo(repo)))


def _hash_path(repo: Path, relative: str) -> str:
    path = repo / relative
    if path.is_symlink():
        return hashlib.sha256(os.readlink(path).encode()).hexdigest()
    if not path.exists():
        return "<missing>"
    if path.is_dir():
        return "<directory>"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture_baseline(path: Path) -> GitBaseline:
    repo = resolve_repo(path)
    common_raw = git(repo, "rev-parse", "--git-common-dir").strip()
    common = Path(common_raw)
    if not common.is_absolute():
        common = repo / common
    dirty = _dirty_paths(repo)
    branch = git(repo, "branch", "--show-current").strip()
    commit = git(repo, "rev-parse", "HEAD").strip()
    return GitBaseline(
        repo=repo,
        git_common_dir=common.resolve(),
        commit=commit,
        branch=branch,
        dirty_paths=tuple(sorted(dirty)),
        path_hashes={relative: _hash_path(repo, relative) for relative in dirty},
    )


def changes_since(baseline: GitBaseline, repo: Path | None = None) -> list[str]:
    target = repo or baseline.repo
    after = _dirty_paths(target)
    candidates = set(baseline.dirty_paths) | after
    changed = {
        path
        for path in candidates
        if baseline.path_hashes.get(path, "<clean>") != (
            _hash_path(target, path) if path in after else "<clean>"
        )
    }
    return sorted(changed)


def normalize_allowed_paths(repo: Path, paths: Sequence[str]) -> list[str]:
    normalized: list[str] = []
    for raw in paths:
        candidate = Path(raw)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise GitOperationError(f"Allowed path must be repository-relative: {raw}")
        resolved = (repo / candidate).resolve()
        try:
            relative = resolved.relative_to(repo.resolve()).as_posix()
        except ValueError as exc:
            raise GitOperationError(f"Allowed path escapes repository: {raw}") from exc
        normalized.append(relative)
    if not normalized:
        raise GitOperationError("At least one allowed path is required")
    return sorted(set(normalized))


def path_is_allowed(path: str, allowed: Sequence[str]) -> bool:
    return any(
        root == "."
        or path == root
        or path.startswith(root.rstrip("/") + "/")
        for root in allowed
    )


def scope_violations(changed: Sequence[str], allowed: Sequence[str]) -> list[str]:
    return sorted(path for path in changed if not path_is_allowed(path, allowed))


def diff_fingerprint(repo: Path) -> str:
    target = resolve_repo(repo)
    digest = hashlib.sha256()
    for relative in sorted(_dirty_paths(target)):
        path = target / relative
        entry = hashlib.sha256()

        def field(value: bytes) -> None:
            entry.update(len(value).to_bytes(8, "big"))
            entry.update(value)

        field(relative.encode())
        if path.is_symlink():
            field(b"L")
            field(os.readlink(path).encode())
        elif not path.exists():
            field(b"D")
        elif path.is_dir():
            raise UnsupportedDirtyPath(
                f"Dirty path is an unsupported directory entry: {relative}"
            )
        elif not stat.S_ISREG(path.stat().st_mode):
            raise UnsupportedDirtyPath(
                f"Dirty path is an unsupported special file: {relative}"
            )
        else:
            field(b"F")
            executable = bool(path.stat().st_mode & 0o111)
            field(b"1" if executable else b"0")
            content = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    content.update(chunk)
            field(content.digest())
        digest.update(entry.digest())
    return digest.hexdigest()


def worktree_paths(repo: Path) -> set[Path]:
    records = git(resolve_repo(repo), "worktree", "list", "--porcelain").splitlines()
    return {
        Path(line.removeprefix("worktree ")).resolve()
        for line in records
        if line.startswith("worktree ")
    }


def branch_exists(repo: Path, branch: str) -> bool:
    completed = subprocess.run(
        ["git", "-C", str(resolve_repo(repo)), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"]
    )
    return completed.returncode == 0
