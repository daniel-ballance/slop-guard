"""Protected-config change detection with checked-root-relative paths and git entry diffing."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

from slop_guard.checks.configs import TrustScan, is_protected
from slop_guard.config import SlopGuardConfig
from slop_guard.defaults import APPROVAL_FILENAME, validate_protected_path
from slop_guard.findings import Finding
from slop_guard.git import (
    git_diff_changed_paths,
    git_show_optional_at_commit,
    git_top_level,
    resolve_merge_base,
    untracked_protected_paths,
)
from slop_guard.git_objects import (
    git_core_file_mode,
    git_entry_at_commit,
    git_unmerged_paths,
    git_worktree_entry,
)
from slop_guard.syntax import path_matches_prefix


def _policy_tables(text: str | None) -> list[str]:
    tool = tomllib.loads(text or "").get("tool")
    return [
        json.dumps(tool.get(key) if isinstance(tool, dict) else None, sort_keys=True)
        for key in ("slop-guard", "slop-guard-verification")
    ]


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
                if _policy_tables(base) != _policy_tables(head):
                    changed.add(name)
            elif base != head:
                changed.add(name)
        except (ValueError, TypeError, RecursionError):
            changed.add(name)
    return changed


def _new_policy(path: Path) -> bool:
    if path.is_symlink() or not path.is_file() or path.name == "waivers.toml":
        return False
    try:
        text = path.read_text(encoding="utf-8")
        if path.name == "pyproject.toml":
            return _policy_tables(text)[0] != "null"
        return isinstance(tomllib.loads(text).get("python"), dict)
    except (ValueError, TypeError, RecursionError):
        return False


def _to_checked_root_rel(repo_rel: str, rel_root_parts: tuple[str, ...]) -> str:
    if not rel_root_parts:
        return repo_rel
    target_parts = repo_rel.split("/")
    common = 0
    limit = min(len(rel_root_parts), len(target_parts))
    while common < limit and rel_root_parts[common] == target_parts[common]:
        common += 1
    up = ("..",) * (len(rel_root_parts) - common)
    rest = tuple(target_parts[common:])
    return "/".join((*up, *rest))


def _to_repo_rel(checked_rel: str, rel_root_posix: str) -> str:
    return f"{rel_root_posix}/{checked_rel}" if rel_root_posix else checked_rel


@dataclass(frozen=True, slots=True)
class ProtectedPath:
    """Changed protected path paired with its base/head object ids and policy flag."""

    path: str
    base: str
    head: str
    is_policy: bool = False
    upstream_only: bool = False
    base_moved: bool = False


def _extended_protected_paths(
    trust: TrustScan,
    config: SlopGuardConfig,
    head: SlopGuardConfig | None,
    diff_paths: tuple[tuple[str, ...], tuple[str, ...]],
) -> tuple[set[str], set[str], Path | None]:
    root = trust.root.resolve()
    scoped, repo_wide = diff_paths
    root_changed = set(trust.untracked)
    explicit: set[str] = set()
    gates: set[str] = set()
    for policy_config in (config,) if head is None else (config, head):
        root_changed.update(p for p in scoped if is_protected(p, policy_config))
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
    if top is not None and top != root:
        rel_root = root.relative_to(top)
        gates.update((p / ".gitignore").as_posix() for p in rel_root.parents)
        top_changed.update(untracked_protected_paths(top, gates))
        top_changed.update(p for p in repo_wide if path_matches_prefix(p, tuple(gates)))
        top_changed.discard((rel_root / APPROVAL_FILENAME).as_posix())
    return root_changed, top_changed, top


def _candidate_repo_paths(
    root: Path,
    top: Path | None,
    root_changed: set[str],
    top_changed: set[str],
) -> dict[str, str]:
    rel_root = root.relative_to(top) if top is not None and top != root else Path()
    rel_root_parts = () if rel_root == Path() else rel_root.parts
    rel_root_posix = "" if rel_root == Path() else rel_root.as_posix()
    candidates: dict[str, str] = {}
    for rel in root_changed:
        if rel != APPROVAL_FILENAME:
            candidates[rel] = _to_repo_rel(rel, rel_root_posix)
    for repo_rel in top_changed:
        display_path = _to_checked_root_rel(repo_rel, rel_root_parts)
        if display_path != APPROVAL_FILENAME:
            candidates[display_path] = repo_rel
    return candidates


def _changed_paths_with_unmerged(
    root: Path, top: Path | None, base_sha: str
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    diff_scoped, diff_wide = git_diff_changed_paths(root, base_sha)
    lookup_dir = top if top is not None else root
    unmerged_wide = git_unmerged_paths(lookup_dir)
    if not unmerged_wide:
        return diff_scoped, diff_wide
    rel_root = root.relative_to(top) if top is not None and top != root else Path()
    prefix = "" if rel_root == Path() else f"{rel_root.as_posix()}/"
    unmerged_scoped = {path[len(prefix) :] for path in unmerged_wide if path.startswith(prefix)}
    return (
        tuple(sorted(set(diff_scoped) | unmerged_scoped)),
        tuple(sorted(set(diff_wide) | unmerged_wide)),
    )


def collect_protected_paths(
    trust: TrustScan,
    base_sha: str,
    config: SlopGuardConfig,
    *,
    extended: bool,
    head: SlopGuardConfig | None = None,
) -> tuple[ProtectedPath, ...]:
    """Collect changed protected paths sorted by UTF-8 bytes, excluding slop-guard.approval."""
    root = trust.root.resolve()
    policy = _policy_changes(root, base_sha)
    top = git_top_level(root)
    diff_paths = _changed_paths_with_unmerged(root, top, base_sha)
    scoped = diff_paths[0]
    root_changed = policy.union({"slop-guard.toml", "waivers.toml"}.intersection(scoped))
    top_changed: set[str] = set()
    if extended:
        ext_root, top_changed, top = _extended_protected_paths(trust, config, head, diff_paths)
        root_changed.update(ext_root)
    candidates = _candidate_repo_paths(root, top, root_changed, top_changed)
    lookup_dir = top if top is not None else root
    file_mode = git_core_file_mode(lookup_dir) if candidates else None
    entries: list[ProtectedPath] = []
    ancestor = resolve_merge_base(root, base_sha) if candidates else base_sha
    ordered = sorted(candidates.items(), key=lambda pair: pair[0].encode("utf-8"))
    for display_path, repo_path in ordered:
        base_entry = git_entry_at_commit(lookup_dir, base_sha, repo_path)
        head_entry = git_worktree_entry(lookup_dir, repo_path, file_mode=file_mode)
        if base_entry == head_entry:
            continue
        validate_protected_path(display_path)
        forked = (
            git_entry_at_commit(lookup_dir, ancestor, repo_path)
            if ancestor != base_sha
            else base_entry
        )
        entries.append(
            ProtectedPath(
                path=display_path,
                base=base_entry,
                head=head_entry,
                is_policy=display_path in policy,
                upstream_only=ancestor != base_sha and forked == head_entry,
                base_moved=forked != base_entry,
            )
        )
    return tuple(entries)


def build_protected_findings(
    root: Path,
    config: SlopGuardConfig,
    entries: tuple[ProtectedPath, ...],
) -> list[Finding]:
    """Build blocking `protected-config-modified` findings for collected protected paths."""
    root = root.resolve()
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
            change="added" if entry.base == "-" else "removed" if entry.head == "-" else "modified",
            reason="upstream_only" if entry.upstream_only else "protected_change",
            blocking=True,
            message=(
                "This path changed only on the target branch. Your copy matches the common "
                "ancestor. Sync your branch and rerun the check."
                if entry.upstream_only
                else adoption
                if entry.is_policy and config.policy_path is None and _new_policy(root / entry.path)
                else f"Protected path {entry.path!r} changed. Revert, or have an owner review it, "
                "run `slop-guard approve --base <ref>` at a terminal, "
                f"and commit `{APPROVAL_FILENAME}`."
            ),
        )
        for entry in entries
    ]


def check_protected_config_changes(
    trust: TrustScan,
    base_sha: str,
    config: SlopGuardConfig,
    *,
    extended: bool,
    head: SlopGuardConfig | None = None,
) -> list[Finding]:
    """Guard policy itself, optionally also the wider rubric."""
    entries = collect_protected_paths(trust, base_sha, config, extended=extended, head=head)
    return build_protected_findings(trust.root, config, entries)
