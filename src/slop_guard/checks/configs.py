"""Shadow tool-config, embedded-git, tracked-gitignored, and protected-config checks."""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from slop_guard.config import SlopGuardConfig
from slop_guard.defaults import APPROVAL_FILENAME, TOOL_CONFIG_FILENAMES
from slop_guard.findings import Finding
from slop_guard.git import (
    git_diff_changed_paths,
    git_show_optional_at_commit,
    git_top_level,
    ignore_matches,
    index_files,
    untracked_protected_paths,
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
    if child_rel not in state.tracked and _is_protected(child_rel, state.config):
        state.untracked.add(child_rel)
    if entry.is_symlink() and (
        _is_protected(child_rel, state.config)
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


def inspect_trust(root: Path, config: SlopGuardConfig) -> TrustScan:
    """Share one directory decision between config protection and the trust walk."""
    top = git_top_level(root)
    state = TrustScan(root, config)
    if top is None:
        _walk_configs_in_dir(state, "", _plain_cache)
        return state
    prefix = root.resolve().relative_to(top)
    state.tracked = index_files(root)
    parents = {parent.as_posix() for path in state.tracked for parent in Path(path).parents}
    with ignore_matches(top, config.policy_sha) as match:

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


def _is_protected(rel: str, config: SlopGuardConfig) -> bool:
    if rel == APPROVAL_FILENAME:
        return False
    return (
        _tool_config(Path(rel).name)
        or Path(rel).name in _PROTECTED_FILES
        or rel in config.allowed_tool_configs
        or path_matches_prefix(rel, config.protected_paths)
    )


def _policy_table(text: str | None) -> str:
    tool = tomllib.loads(text or "").get("tool")
    table = tool.get("slop-guard") if isinstance(tool, dict) else None
    return json.dumps(table, sort_keys=True)


def _policy_changes(root: Path, base_sha: str) -> set[str]:
    changed = set()
    for name in ("slop-guard.toml", "waivers.toml", "pyproject.toml"):
        base = git_show_optional_at_commit(root, base_sha, name)
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            changed.add(name)
            continue
        try:
            head = path.read_bytes().decode() if path.is_file() else None
            if name == "pyproject.toml":
                if _policy_table(base) != _policy_table(head):
                    changed.add(name)
            elif base != head:
                changed.add(name)
        except (ValueError, TypeError):
            changed.add(name)
    return changed


def _new_policy(path: Path) -> bool:
    if path.is_symlink() or not path.is_file() or path.name == "waivers.toml":
        return False
    try:
        text = path.read_text(encoding="utf-8")
        if path.name == "pyproject.toml":
            return _policy_table(text) != "null"
        return isinstance(tomllib.loads(text).get("python"), dict)
    except (ValueError, TypeError):
        return False


@dataclass(frozen=True, slots=True)
class ProtectedPath:
    """Changed protected path paired with the directory it resolves against."""

    path: str
    base_dir: Path
    is_policy: bool = False


def _extended_protected_paths(
    trust: TrustScan,
    config: SlopGuardConfig,
    head: SlopGuardConfig | None,
    diff_paths: tuple[tuple[str, ...], tuple[str, ...]],
) -> tuple[set[str], set[str], Path | None]:
    root = trust.root
    scoped, repo_wide = diff_paths
    root_changed = set(trust.untracked)
    explicit: set[str] = set()
    gates: set[str] = set()
    for policy_config in (config,) if head is None else (config, head):
        root_changed.update(p for p in scoped if _is_protected(p, policy_config))
        gates.update(policy_config.protected_paths)
        explicit.update(policy_config.protected_paths)
        explicit.update(policy_config.allowed_tool_configs)
    if head is not None:
        discovered = set(head.lock_paths or ())
        discovered.update(f"{p}/pyproject.toml" for p in head.nested_projects)
        root_changed.update(discovered.difference(config.base_files or ()))
    root_changed.update(untracked_protected_paths(root, explicit))
    top_changed: set[str] = set()
    top = git_top_level(root)
    if top is not None and top != root.resolve():
        rel_root = root.resolve().relative_to(top)
        gates.update((p / ".gitignore").as_posix() for p in rel_root.parents)
        top_changed.update(untracked_protected_paths(top, gates))
        top_changed.update(p for p in repo_wide if path_matches_prefix(p, tuple(gates)))
        top_changed.discard((rel_root / APPROVAL_FILENAME).as_posix())
    return root_changed, top_changed, top


def collect_protected_paths(
    trust: TrustScan,
    base_sha: str,
    config: SlopGuardConfig,
    *,
    extended: bool,
    head: SlopGuardConfig | None = None,
) -> tuple[ProtectedPath, ...]:
    """Collect changed protected paths sorted by UTF-8 bytes, excluding slop-guard.approval."""
    root = trust.root
    policy = _policy_changes(root, base_sha)
    diff_paths = git_diff_changed_paths(root, base_sha)
    scoped = diff_paths[0]
    root_changed = policy.union({"slop-guard.toml", "waivers.toml"}.intersection(scoped))
    top_changed: set[str] = set()
    top: Path | None = None
    if extended:
        ext_root, top_changed, top = _extended_protected_paths(trust, config, head, diff_paths)
        root_changed.update(ext_root)
    root_changed.discard(APPROVAL_FILENAME)
    top_changed.discard(APPROVAL_FILENAME)
    all_paths = sorted(root_changed | top_changed, key=lambda rel: rel.encode("utf-8"))
    return tuple(
        ProtectedPath(
            path=rel,
            base_dir=root if rel in root_changed or top is None else top,
            is_policy=rel in policy,
        )
        for rel in all_paths
    )


def check_protected_config_changes(
    trust: TrustScan,
    base_sha: str,
    config: SlopGuardConfig,
    *,
    extended: bool,
    head: SlopGuardConfig | None = None,
) -> list[Finding]:
    """Guard policy itself, optionally also the wider rubric."""
    root = trust.root
    entries = collect_protected_paths(trust, base_sha, config, extended=extended, head=head)
    adoption = (
        "The base has no slop-guard policy. This looks like first adoption. "
        "An owner should review the policy file, run `slop-guard approve --base <ref>` "
        f"at a terminal, and commit `{APPROVAL_FILENAME}`."
    )
    return [
        Finding(
            rule="protected-config-modified",
            path=entry.path,
            line=1,
            fingerprint=entry.path,
            blocking=True,
            message=(
                adoption
                if entry.is_policy and config.policy_path is None and _new_policy(root / entry.path)
                else f"Protected path {entry.path!r} changed. Revert, or have an owner review it, "
                "run `slop-guard approve --base <ref>` at a terminal, "
                f"and commit `{APPROVAL_FILENAME}`."
            ),
        )
        for entry in entries
    ]
