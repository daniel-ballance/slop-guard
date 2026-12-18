"""Shadow tool-config, embedded-git, tracked-gitignored, and protected-config checks."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from slop_guard.config import SlopGuardConfig
from slop_guard.defaults import APPROVAL_FILENAME, TOOL_CONFIG_FILENAMES
from slop_guard.findings import Finding
from slop_guard.git import (
    git_top_level,
    ignore_matches,
    index_files,
)
from slop_guard.syntax import path_matches_prefix


def _is_embedded_git_dir(abs_dir: Path) -> bool:
    return (
        (abs_dir / "HEAD").is_file()
        and (abs_dir / "objects").is_dir()
        and (abs_dir / "refs").is_dir()
    )


def _tool_config(name: str) -> bool:
    return name in TOOL_CONFIG_FILENAMES or name.startswith(".markdownlint-cli2.")


_PROTECTED_FILES = {"uv.lock", ".python-version", "conftest.py", ".gitignore"}
_PLAIN_CACHES = {
    ".venv",
    "venv",
    "node_modules",
    ".tox",
    ".nox",
    "mutants",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}


@dataclass(slots=True)
class TrustScan:
    root: Path
    config: SlopGuardConfig
    tracked: set[str] = field(default_factory=set)
    untracked: set[str] = field(default_factory=set)
    symlinks: set[str] = field(default_factory=set)
    findings: list[Finding] = field(default_factory=list)
    conftests: list[Path] = field(default_factory=list)


def _check_entry(state: TrustScan, entry: os.DirEntry[str], child_rel: str) -> None:
    if child_rel not in state.tracked and is_protected(child_rel, state.config):
        state.untracked.add(child_rel)
    if entry.is_symlink() and (
        is_protected(child_rel, state.config)
        or entry.is_dir()
        or any(p.startswith(f"{child_rel}/") for p in state.tracked)
    ):
        state.symlinks.add(child_rel)
        state.findings.append(
            Finding(
                rule="escaping-symlink",
                path=child_rel,
                line=1,
                blocking=True,
                message=f"Replace linked directory or protected file {child_rel!r}.",
            )
        )
    if _tool_config(entry.name) and child_rel not in state.config.allowed_tool_configs:
        state.findings.append(
            Finding(
                rule="no-shadow-tool-config",
                path=child_rel,
                line=1,
                fingerprint=child_rel,
                blocking=True,
                message=(
                    f"Unapproved tool configuration {child_rel!r}. Remove it or have owners "
                    "review this exact path in allowed_tool_configs."
                ),
            )
        )
    if entry.name == "conftest.py" and entry.is_file(follow_symlinks=False):
        state.conftests.append(Path(entry.path))


def _walk_configs_in_dir(state: TrustScan, rel_dir: str, ignored: Callable[[str], bool]) -> None:
    abs_dir = state.root / rel_dir
    if rel_dir and (
        _is_embedded_git_dir(abs_dir)
        or (abs_dir / ".git").exists()
        or (abs_dir / ".git").is_symlink()
    ):
        state.findings.append(
            Finding(
                rule="no-embedded-git-repo",
                path=rel_dir,
                line=1,
                blocking=True,
                message=f"Remove embedded git metadata from {rel_dir!r}.",
            )
        )
        return

    with os.scandir(abs_dir) as stream:
        entries = sorted(stream, key=lambda e: e.name)

    for entry in entries:
        child_rel = entry.name if not rel_dir else f"{rel_dir}/{entry.name}"
        if child_rel == ".git":
            continue
        if entry.is_dir(follow_symlinks=False):
            if ignored(child_rel):
                continue
            _walk_configs_in_dir(state, child_rel, ignored)
        else:
            _check_entry(state, entry, child_rel)


def _plain_cache(rel: str) -> bool:
    return Path(rel).name in _PLAIN_CACHES


def inspect_trust(root: Path, config: SlopGuardConfig, *, quiet: bool = False) -> TrustScan:
    """Share one directory decision between config protection and the trust walk."""
    root = root.resolve()
    top = git_top_level(root)
    state = TrustScan(root, config)
    if top is None:
        _walk_configs_in_dir(state, "", _plain_cache)
        return state
    prefix = root.relative_to(top)
    state.tracked = index_files(root)
    parents = {parent.as_posix() for path in state.tracked for parent in Path(path).parents}
    with ignore_matches(top, config.policy_sha, quiet=quiet) as match:

        def skip(rel: str) -> bool:
            return rel not in parents and (
                _plain_cache(rel) or match((prefix / rel).as_posix() + "/")
            )

        _walk_configs_in_dir(state, "", skip)
        ignored = {
            p
            for p in state.tracked
            if not path_matches_prefix(p, tuple(state.symlinks)) and match((prefix / p).as_posix())
        }
        if config.policy_sha is not None:
            ignored.update(index_files(root, ignored=True))
    state.findings.extend(_tracked_findings(ignored))
    return state


def _tracked_findings(paths: set[str]) -> list[Finding]:
    """Flag git-tracked files matched by .gitignore that linters may silently skip."""
    return [
        Finding(
            rule="tracked-gitignored-file",
            path=rel,
            line=1,
            fingerprint=rel,
            blocking=True,
            message=(
                f"Tracked file {rel!r} is ignored by .gitignore and can evade linters. "
                "Unignore the file or untrack generated artifacts."
            ),
        )
        for rel in sorted(paths)
    ]


def is_protected(rel: str, config: SlopGuardConfig) -> bool:
    """Return True when rel is a protected tool config, lockfile, ignore file, or gate path."""
    if rel == APPROVAL_FILENAME:
        return False
    return (
        _tool_config(Path(rel).name)
        or Path(rel).name in _PROTECTED_FILES
        or rel in config.allowed_tool_configs
        or path_matches_prefix(rel, config.protected_paths)
    )
