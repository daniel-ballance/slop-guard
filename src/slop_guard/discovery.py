"""Repository source-root and uv workspace member discovery (disk and git-tree modes)."""

from __future__ import annotations

import fnmatch
from pathlib import Path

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
    dirs: set[str] = set()
    for rel in tree_files:
        parts = norm_rel(rel).split("/")
        for depth in range(1, len(parts)):
            dirs.add("/".join(parts[:depth]))
    matched: set[str] = set()
    for pat in patterns:
        depth = pat.count("/")
        for candidate in dirs:
            if candidate.count("/") == depth and fnmatch.fnmatch(candidate, pat):
                matched.add(candidate)
    return sorted(matched)


def workspace_member_dirs(root: Path, parsed_pyproject: dict[str, object]) -> list[str]:
    """Resolve uv workspace member directories from the local filesystem."""
    matched: set[str] = set()
    for pattern in _workspace_member_patterns(parsed_pyproject):
        for candidate in sorted(root.glob(pattern)):
            if candidate.is_dir():
                matched.add(candidate.relative_to(root).as_posix())
    return sorted(matched)


def detect_source_roots_from_tree(
    tree_files: tuple[str, ...],
    exclude_paths: tuple[str, ...],
    parsed_pyproject: dict[str, object],
) -> tuple[str, ...]:
    """Infer source roots strictly from an immutable git commit tree."""
    file_set = {norm_rel(item) for item in tree_files}
    ws_dirs = workspace_member_dirs_from_tree(tree_files, parsed_pyproject)
    if ws_dirs:
        return tuple(
            f"{member}/src" if any(f.startswith(f"{member}/src/") for f in file_set) else member
            for member in ws_dirs
        )
    if any(f.startswith("src/") for f in file_set):
        return ("src",)
    excluded = set(exclude_paths) | NON_SOURCE_DIRS
    detected = sorted(
        {
            f.split("/", 1)[0]
            for f in file_set
            if f.endswith("/__init__.py")
            and f.count("/") == 1
            and not f.startswith(".")
            and f.split("/", 1)[0] not in excluded
        }
    )
    return tuple(detected)


def detect_source_roots(
    root: Path,
    exclude_paths: tuple[str, ...],
    *,
    parsed_pyproject: dict[str, object] | None = None,
) -> tuple[str, ...]:
    """Infer source roots (uv workspace members, src/, or flat packages) when omitted."""
    if parsed_pyproject is not None:
        ws_dirs = workspace_member_dirs(root, parsed_pyproject)
        if ws_dirs:
            return tuple(
                f"{member}/src" if (root / member / "src").is_dir() else member
                for member in ws_dirs
            )
    if (root / "src").is_dir():
        return ("src",)
    excluded = set(exclude_paths) | NON_SOURCE_DIRS
    detected = [
        child.name
        for child in sorted(root.iterdir())
        if child.is_dir()
        and not child.name.startswith(".")
        and child.name not in excluded
        and (child / "__init__.py").is_file()
    ]
    return tuple(detected)
