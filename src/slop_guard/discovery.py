"""Repository source-root and uv workspace member discovery (disk and git-tree modes)."""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path

from slop_guard.defaults import GLOBAL_EXCLUDED_SEGMENTS

NON_SOURCE_DIRS: frozenset[str] = frozenset(
    {
        "benchmarks",
        "docs",
        "examples",
        "scripts",
        "tests",
        "verification",
    }
)


def norm_rel(raw: str) -> str:
    """Normalize a repository-relative POSIX path without leading or trailing slashes."""
    return raw.strip().replace("\\", "/").strip("/")


def _workspace_member_patterns(parsed_pyproject: dict[str, object]) -> list[str]:
    tool = parsed_pyproject.get("tool", {})
    if not isinstance(tool, dict):
        return []
    uv_cfg = tool.get("uv", {})
    if not isinstance(uv_cfg, dict):
        return []
    ws = uv_cfg.get("workspace", {})
    if not isinstance(ws, dict):
        return []
    members = ws.get("members", [])
    if not isinstance(members, list):
        return []
    return [norm_rel(p) for p in members if isinstance(p, str) and p.strip()]


def workspace_member_dirs_from_tree(
    tree_files: tuple[str, ...],
    parsed_pyproject: dict[str, object],
) -> list[str]:
    """Resolve uv workspace member directories strictly from a git tree file list."""
    patterns = _workspace_member_patterns(parsed_pyproject)
    if not patterns:
        return []
    dirs = {
        rel.removesuffix("/pyproject.toml") for rel in tree_files if rel.endswith("/pyproject.toml")
    }
    matched: set[str] = set()
    for pat in patterns:
        depth = pat.count("/")
        for candidate in dirs:
            if candidate.count("/") == depth and fnmatch.fnmatch(candidate, pat):
                matched.add(candidate)
    return sorted(matched)


def is_path_excluded(rel_path: str, exclude_paths: tuple[str, ...]) -> bool:
    """Return True when rel_path matches a root-anchored exclude or ignored segment."""
    norm = norm_rel(rel_path)
    if not norm:
        return False
    for prefix in exclude_paths:
        clean = norm_rel(prefix)
        if clean and (norm == clean or norm.startswith(f"{clean}/")):
            return True
    return any(part in GLOBAL_EXCLUDED_SEGMENTS for part in norm.split("/"))


def disk_files(root: Path, excludes: tuple[str, ...]) -> tuple[str, ...]:
    """Collect paths for layout inference without following links or entering caches."""
    files: list[str] = []
    for parent, dirs, names in os.walk(root):
        rel = Path(parent).relative_to(root)
        dirs[:] = [d for d in dirs if not is_path_excluded((rel / d).as_posix(), excludes)]
        files.extend((rel / name).as_posix() for name in names)
        files.extend(f"{(rel / d).as_posix()}/" for d in dirs)
    return tuple(files)


@dataclass(frozen=True, slots=True)
class Layout:
    sources: tuple[str, ...]
    tests: tuple[str, ...]
    projects: tuple[str, ...]
    locks: tuple[str, ...]


def discover_layout(
    files: tuple[str, ...] | None, members: list[str], excludes: tuple[str, ...]
) -> Layout:
    """Use the same project and test conventions for disk and immutable trees."""
    if files is None:
        return Layout(("src",), ("tests",), (), ())
    paths = {p for p in files if not is_path_excluded(p, excludes)}
    dirs = {parent.as_posix() for p in paths for parent in Path(p).parents}
    dirs.update(p.rstrip("/") for p in paths if p.endswith("/"))
    projects = sorted(
        p.removesuffix("/pyproject.toml") for p in paths if p.endswith("/pyproject.toml")
    )
    sources = {f"{m}/src" if f"{m}/src" in dirs else m for m in members}
    if "src" in dirs:
        sources.add("src")
    elif not members:
        sources.update(
            p.split("/")[0]
            for p in paths
            if p.endswith("/__init__.py")
            and p.count("/") == 1
            and not p.startswith(".")
            and p.split("/")[0] not in NON_SOURCE_DIRS
        )
    sources.update(f"{m}/src" for m in projects if f"{m}/src" in dirs)
    tests = {d for d in dirs if Path(d).name == "tests"}
    scripts = {
        Path(p).parent.as_posix()
        for p in paths
        if p.endswith((".py", ".pyi")) and Path(p).parent.name == "scripts"
    }
    sources.update(
        d
        for d in scripts
        if not any(t.startswith(f"{d}/") for t in tests) and "tests" not in Path(d).parts
    )
    locks = tuple(sorted(p for p in paths if Path(p).name == "uv.lock"))
    return Layout(tuple(sorted(sources)), tuple(sorted(tests)), tuple(projects), locks)


def detect_source_roots(
    root: Path, exclude_paths: tuple[str, ...], *, parsed_pyproject: dict[str, object] | None = None
) -> tuple[str, ...]:
    """Infer configured workspace members, packages and standalone scripts."""
    files = disk_files(root, exclude_paths)
    members = workspace_member_dirs_from_tree(files, parsed_pyproject or {})
    return discover_layout(files, members, exclude_paths).sources
