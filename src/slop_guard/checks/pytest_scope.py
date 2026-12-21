"""Dual-gated filtering of excluded fixture conftest.py files outside pytest collection."""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from slop_guard.checks.pytest_config import (
    PYTEST_CONFIGS,
    find_active_pytest_section,
    has_symlink_component,
    has_unsafe_addopts,
    is_invalid_rel_path,
    parse_option_list,
)
from slop_guard.config import SlopGuardConfig
from slop_guard.defaults import DEFAULT_ALLOWED_PYTEST_HOOKS, GLOBAL_EXCLUDED_SEGMENTS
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
    try:
        matches = list(root.glob(entry))
    except OSError:
        return None
    found: set[str] = set()
    for match in matches:
        rel = match.relative_to(root).as_posix()
        if has_symlink_component(root, rel) or not match.resolve().is_relative_to(root_resolved):
            return None
        target = match if match.is_dir() else match.parent
        target_rel = target.relative_to(root).as_posix()
        found.add("" if target_rel == "." else target_rel)
    return found, bool(found)


def _test_child_dirs(start_dir: Path, prefix: str) -> list[str] | None:
    try:
        with os.scandir(start_dir) as stream:
            return [
                entry.name if not prefix else f"{prefix}/{entry.name}"
                for entry in stream
                if entry.is_dir(follow_symlinks=False) and entry.name.casefold().startswith("test")
            ]
    except OSError:
        return None


def _starting_roots(
    root: Path, config: SlopGuardConfig, testpaths: tuple[str, ...]
) -> set[str] | None:
    starting: set[str] = {*config.test_roots, *config.implicit_test_roots}
    any_existing = False
    root_resolved = root.resolve() if testpaths else root
    for entry in testpaths:
        expanded = _expand_testpath(root, root_resolved, entry)
        if expanded is None:
            return None
        paths, matched = expanded
        starting.update(paths)
        any_existing = any_existing or matched
    if not any_existing:
        starting.add("")
    return starting


def _allowed_nested_project_dirs(config: SlopGuardConfig) -> set[str]:
    return {
        path.parent.as_posix()
        for rel in config.allowed_tool_configs
        if (path := PurePosixPath(rel)).name in PYTEST_CONFIGS and path.parent != PurePosixPath(".")
    }


def _protected_roots(
    root: Path, config: SlopGuardConfig, testpaths: tuple[str, ...]
) -> frozenset[str] | None:
    starting = _starting_roots(root, config, testpaths)
    if starting is None:
        return None
    protected: set[str] = (
        set(starting)
        | set(config.source_roots)
        | set(config.nested_projects)
        | _allowed_nested_project_dirs(config)
    )
    for start in starting:
        if start and has_symlink_component(root, start):
            return None
        start_dir = root if not start else root / start
        if not start_dir.is_dir():
            continue
        children = _test_child_dirs(start_dir, start)
        if children is None:
            return None
        protected.update(children)
    return frozenset(p.casefold() for p in protected if p)


def _parse_scope_options(
    section: dict[str, object],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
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
    return norecursedirs, testpaths, addopts, pythonpath


def _build_scope(root: Path, config: SlopGuardConfig) -> _PytestScope | None:
    if not set(config.allowed_pytest_hooks).issubset(DEFAULT_ALLOWED_PYTEST_HOOKS):
        return None
    section = find_active_pytest_section(root, config)
    parsed = _parse_scope_options(section) if section is not None else None
    if parsed is None:
        return None
    norecursedirs, testpaths, addopts, pythonpath = parsed
    if has_unsafe_addopts(addopts) or _has_overlapping_pythonpath(root, config, pythonpath):
        return None
    protected_cf = _protected_roots(root, config, testpaths)
    return None if protected_cf is None else _PytestScope(norecursedirs, protected_cf)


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


def _dir_has_manifest(directory: Path) -> bool:
    try:
        return any(
            (directory / name).is_symlink() or (directory / name).is_file()
            for name in PYTEST_CONFIGS
        )
    except OSError:
        return True


def _has_nested_project_manifest(root: Path, rel: str) -> bool:
    return any(
        _dir_has_manifest(root / parent)
        for parent in PurePosixPath(rel).parents
        if parent != PurePosixPath(".")
    )


def _child_dirs(directory: Path) -> list[Path] | None:
    try:
        with os.scandir(directory) as stream:
            entries = list(stream)
    except OSError:
        return None
    children: list[Path] = []
    for entry in entries:
        if entry.is_symlink():
            return None
        if entry.is_dir(follow_symlinks=False) and entry.name not in GLOBAL_EXCLUDED_SEGMENTS:
            children.append(Path(entry.path))
    return children


def _has_descendant_manifest(directory: Path) -> bool:
    pending = [directory]
    while pending:
        current = pending.pop()
        if _dir_has_manifest(current):
            return True
        children = _child_dirs(current)
        if children is None:
            return True
        pending.extend(children)
    return False


def _should_skip_conftest(
    root: Path, rel: str, config: SlopGuardConfig, scope: _PytestScope
) -> bool:
    if not path_matches_prefix(rel, config.explicit_exclude_paths):
        return False
    if path_matches_prefix(rel, config.nested_projects) or _has_nested_project_manifest(root, rel):
        return False
    for parent in PurePosixPath(rel).parents:
        if parent == PurePosixPath("."):
            continue
        if (
            not _is_protected(parent, scope.protected_cf)
            and _matches_norecursedirs(parent, scope.norecursedirs)
            and not _has_descendant_manifest(root / parent)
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
        if _should_skip_conftest(root, rel, config, scope):
            skipped.append(rel)
        else:
            kept.append(path)
    return kept, tuple(sorted(skipped))
