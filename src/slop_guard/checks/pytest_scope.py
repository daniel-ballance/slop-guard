"""Dual-gated filtering of excluded fixture conftest.py files outside pytest collection."""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from slop_guard.checks.pytest_config import (
    find_active_pytest_section,
    has_symlink_component,
    has_unsafe_addopts,
    is_invalid_rel_path,
    parse_option_list,
)
from slop_guard.config import SlopGuardConfig
from slop_guard.syntax import path_matches_prefix

_GLOB_CHARS = frozenset("*?[")


@dataclass(frozen=True, slots=True)
class _PytestScope:
    norecursedirs: tuple[str, ...]
    protected_cf: frozenset[str]


def _has_overlapping_pythonpath(
    root: Path, config: SlopGuardConfig, pythonpath: tuple[str, ...]
) -> bool:
    for entry in pythonpath:
        if is_invalid_rel_path(entry):
            return True
        clean = PurePosixPath(entry).as_posix()
        if clean in ("", ".") or has_symlink_component(root, clean):
            return True
        if path_matches_prefix(clean, config.explicit_exclude_paths) or any(
            path_matches_prefix(ex, (clean,)) for ex in config.explicit_exclude_paths
        ):
            return True
    return False


def _expand_literal_testpath(root: Path, entry: str) -> tuple[set[str], bool] | None:
    clean = PurePosixPath(entry).as_posix()
    if clean in ("", "."):
        return {""}, True
    if has_symlink_component(root, clean):
        return None
    target = root / clean
    if not target.exists():
        return {clean}, False
    resolved = target if target.is_dir() else target.parent
    rel = resolved.relative_to(root).as_posix()
    return {"" if rel == "." else rel}, True


def _expand_testpath(root: Path, root_resolved: Path, entry: str) -> tuple[set[str], bool] | None:
    if is_invalid_rel_path(entry):
        return None
    if not any(ch in _GLOB_CHARS for ch in entry):
        return _expand_literal_testpath(root, entry)
    if "**" in entry:
        return None
    matches = list(root.glob(entry))
    found: set[str] = set()
    for match in matches:
        rel = match.relative_to(root).as_posix()
        if has_symlink_component(root, rel) or not match.resolve().is_relative_to(root_resolved):
            return None
        target = match if match.is_dir() else match.parent
        target_rel = target.relative_to(root).as_posix()
        found.add("" if target_rel == "." else target_rel)
    return found, bool(found)


def _test_child_dirs(start_dir: Path, prefix: str) -> list[str]:
    with os.scandir(start_dir) as stream:
        return [
            entry.name if not prefix else f"{prefix}/{entry.name}"
            for entry in stream
            if entry.is_dir(follow_symlinks=False) and entry.name.casefold().startswith("test")
        ]


def _protected_roots(
    root: Path, config: SlopGuardConfig, testpaths: tuple[str, ...]
) -> frozenset[str] | None:
    starting: set[str] = {*config.test_roots, *config.implicit_test_roots}
    any_existing = False
    if testpaths:
        root_resolved = root.resolve()
        for entry in testpaths:
            expanded = _expand_testpath(root, root_resolved, entry)
            if expanded is None:
                return None
            paths, matched = expanded
            starting.update(paths)
            any_existing = any_existing or matched
    if not any_existing:
        starting.add("")
    protected: set[str] = set(starting) | set(config.source_roots) | set(config.nested_projects)
    for start in starting:
        if start and has_symlink_component(root, start):
            return None
        start_dir = root if not start else root / start
        if start_dir.is_dir():
            protected.update(_test_child_dirs(start_dir, start))
    return frozenset(p.casefold() for p in protected if p)


def _build_scope(root: Path, config: SlopGuardConfig) -> _PytestScope | None:
    section = find_active_pytest_section(root, config)
    if section is None:
        return None
    norecursedirs = parse_option_list(section.get("norecursedirs"), required=True)
    testpaths = parse_option_list(section.get("testpaths"))
    addopts = parse_option_list(section.get("addopts"))
    pythonpath = parse_option_list(section.get("pythonpath"))
    if (
        norecursedirs is None
        or not norecursedirs
        or testpaths is None
        or addopts is None
        or pythonpath is None
    ):
        return None
    if has_unsafe_addopts(addopts) or _has_overlapping_pythonpath(root, config, pythonpath):
        return None
    protected_cf = _protected_roots(root, config, testpaths)
    if protected_cf is None:
        return None
    return _PytestScope(norecursedirs=norecursedirs, protected_cf=protected_cf)


def _matches_norecursedirs(directory: PurePosixPath, patterns: tuple[str, ...]) -> bool:
    posix = directory.as_posix()
    for pat in patterns:
        if is_invalid_rel_path(pat):
            continue
        if "/" in pat:
            if fnmatch.fnmatchcase(f"/{posix}", f"*/{pat}"):
                return True
        elif fnmatch.fnmatchcase(directory.name, pat):
            return True
    return False


def _is_protected(directory: PurePosixPath, protected_cf: frozenset[str]) -> bool:
    d_cf = directory.as_posix().casefold()
    return any(r == d_cf or r.startswith(f"{d_cf}/") for r in protected_cf)


def _should_skip_conftest(rel: str, config: SlopGuardConfig, scope: _PytestScope) -> bool:
    if not path_matches_prefix(rel, config.explicit_exclude_paths):
        return False
    if path_matches_prefix(rel, config.nested_projects):
        return False
    for parent in PurePosixPath(rel).parents:
        if parent == PurePosixPath("."):
            continue
        if not _is_protected(parent, scope.protected_cf) and _matches_norecursedirs(
            parent, scope.norecursedirs
        ):
            return True
    return False


def filter_conftests(
    root: Path, config: SlopGuardConfig, conftests: list[Path]
) -> tuple[list[Path], tuple[str, ...]]:
    """Skip excluded fixture conftest.py files gated by explicit exclude_paths and norecursedirs."""
    if not config.explicit_exclude_paths or not conftests:
        return conftests.copy(), ()
    scope = _build_scope(root, config)
    if scope is None:
        return conftests.copy(), ()
    kept: list[Path] = []
    skipped: list[str] = []
    for path in conftests:
        rel = path.relative_to(root).as_posix()
        if _should_skip_conftest(rel, config, scope):
            skipped.append(rel)
        else:
            kept.append(path)
    return kept, tuple(sorted(skipped))
