"""Git entry lookups (`<mode>:<oid>` or `'-'`) for commits, index, symlinks, and worktree."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from slop_guard.git import GitTrustError, git_top_level, index_files, run_git_bytes

_LS_TREE_FIELDS = 3
_LS_FILES_STAGE_FIELDS = 3
_BLOB_MODES = frozenset({b"100644", b"100755", b"120000"})
_SUBMODULE_MODE = b"160000"
_EXEC_MODE = b"100755"
type _IndexEntries = dict[bytes, list[tuple[bytes, bytes, bytes]]]


def git_unmerged_paths(base_dir: Path) -> set[str]:
    """Return repository-relative paths that currently have unresolved index stages."""
    proc = run_git_bytes(base_dir, ["ls-files", "--unmerged", "-z"])
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to list unmerged index paths: {error}"
        raise GitTrustError(msg)
    return {
        os.fsdecode(entry.split(b"\t", 1)[1])
        for entry in proc.stdout.split(b"\0")
        if b"\t" in entry
    }


def git_submodule_dirs(root: Path) -> frozenset[str]:
    """Return root-relative paths that are submodule (`160000`) entries in the index."""
    proc = run_git_bytes(root, ["ls-files", "--stage", "-z"])
    if proc.returncode != 0:
        if git_top_level(root) is None:
            return frozenset()
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to list submodule entries: {error}"
        raise GitTrustError(msg)
    submodules: set[str] = set()
    for entry in proc.stdout.split(b"\0"):
        if b"\t" not in entry:
            continue
        header, name = entry.split(b"\t", 1)
        parts = header.split()
        if len(parts) == _LS_FILES_STAGE_FIELDS and parts[0] == _SUBMODULE_MODE:
            submodules.add(os.fsdecode(name))
    return frozenset(submodules)


def git_core_file_mode(base_dir: Path) -> bool:
    """Return repository-local `core.fileMode` (True when unset)."""
    proc = run_git_bytes(base_dir, ["config", "--type=bool", "--get", "core.fileMode"])
    if proc.returncode == 0:
        return proc.stdout.strip().lower() != b"false"
    if proc.returncode == 1:
        return True
    error = proc.stderr.decode(errors="replace").strip()
    msg = f"Failed to read core.fileMode: {error}"
    raise GitTrustError(msg)


def git_entry_at_commit(base_dir: Path, commit_sha: str, rel_path: str) -> str:
    """Return `<mode>:<oid>` for `rel_path` at `commit_sha`, or `'-'` if absent or a tree."""
    proc = run_git_bytes(
        base_dir, ["--literal-pathspecs", "ls-tree", "-z", commit_sha, "--", rel_path]
    )
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to inspect {rel_path!r} at {commit_sha}: {error}"
        raise GitTrustError(msg)
    target_bytes = os.fsencode(rel_path)
    for entry in proc.stdout.split(b"\0"):
        if not entry:
            continue
        header, name = entry.split(b"\t", 1)
        if name != target_bytes:
            continue
        parts = header.split()
        if len(parts) != _LS_TREE_FIELDS:
            return "-"
        mode, kind, oid = parts
        if (kind == b"blob" and mode in _BLOB_MODES) or (
            kind == b"commit" and mode == _SUBMODULE_MODE
        ):
            return f"{mode.decode('ascii')}:{oid.decode('ascii')}"
        return "-"
    return "-"


def _parse_stage_entries(raw_stdout: bytes, targets: frozenset[bytes]) -> _IndexEntries:
    entries: _IndexEntries = {}
    for entry in raw_stdout.split(b"\0"):
        if not entry:
            continue
        header, name = entry.split(b"\t", 1)
        if name not in targets:
            continue
        parts = header.split()
        if len(parts) == _LS_FILES_STAGE_FIELDS:
            entries.setdefault(name, []).append((parts[0], parts[1], parts[2]))
    return entries


def _query_index_entries(base_dir: Path, rel_paths: tuple[str, ...]) -> _IndexEntries:
    if not rel_paths:
        return {}
    proc = run_git_bytes(
        base_dir, ["--literal-pathspecs", "ls-files", "--stage", "-z", "--", *rel_paths]
    )
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to inspect index entries: {error}"
        raise GitTrustError(msg)
    targets = frozenset(os.fsencode(item) for item in rel_paths)
    return _parse_stage_entries(proc.stdout, targets)


def _proper_ancestors(rel_path: str) -> tuple[str, ...]:
    parts = [part for part in rel_path.split("/") if part]
    return tuple("/".join(parts[:idx]) for idx in range(1, len(parts)))


def _has_symlink_ancestor(base_dir: Path, ancestors: tuple[str, ...]) -> bool:
    for anc in ancestors:
        try:
            anc_stat = (base_dir / anc).lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if stat.S_ISLNK(anc_stat.st_mode):
            return True
    return False


def _has_submodule_ancestor(base_dir: Path, ancestors: tuple[str, ...]) -> bool:
    entries = _query_index_entries(base_dir, ancestors)
    for anc in ancestors:
        matches = [
            stage for mode, _, stage in entries.get(os.fsencode(anc), ()) if mode == _SUBMODULE_MODE
        ]
        if not matches:
            continue
        if b"0" in matches:
            return True
        msg = f"Unmerged submodule entry in index for {anc!r}"
        raise GitTrustError(msg)
    return False


def _hash_git_object(
    base_dir: Path, rel_path: str, args: list[str], data: bytes | None = None
) -> str:
    proc = run_git_bytes(base_dir, args, data)
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to hash {rel_path!r}: {error}"
        raise GitTrustError(msg)
    return proc.stdout.decode("ascii").strip()


def _regular_file_mode(
    base_dir: Path,
    rel_path: str,
    target_stat: os.stat_result,
    *,
    file_mode: bool | None = None,
) -> str:
    use_file_mode = git_core_file_mode(base_dir) if file_mode is None else file_mode
    if use_file_mode:
        return "100755" if (target_stat.st_mode & stat.S_IXUSR) else "100644"
    entries = _query_index_entries(base_dir, (rel_path,)).get(os.fsencode(rel_path), ())
    if not entries:
        return "100644"
    stage0 = [mode for mode, _, stage in entries if stage == b"0"]
    if not stage0:
        msg = f"Unmerged index entry for {rel_path!r}"
        raise GitTrustError(msg)
    return "100755" if stage0[0] == _EXEC_MODE else "100644"


def _is_under_submodule(rel: str, submodules: frozenset[str]) -> bool:
    return any(rel == sub or rel.startswith(f"{sub}/") for sub in submodules)


def _is_present_file(root: Path, rel: str, dir_links: dict[str, bool]) -> bool:
    for anc in _proper_ancestors(rel):
        is_link = dir_links.get(anc)
        if is_link is None:
            try:
                is_link = stat.S_ISLNK((root / anc).lstat().st_mode)
            except (FileNotFoundError, NotADirectoryError):
                return False
            dir_links[anc] = is_link
        if is_link:
            return False
    try:
        target_stat = (root / rel).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISREG(target_stat.st_mode) or stat.S_ISLNK(target_stat.st_mode)


def git_visible_files(root: Path) -> tuple[str, ...]:
    """List root-relative tracked present files plus untracked non-ignored files for W."""
    submodules = git_submodule_dirs(root)
    tracked = index_files(root)
    proc = run_git_bytes(root, ["ls-files", "--others", "--exclude-per-directory=.gitignore", "-z"])
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to list untracked files: {error}"
        raise GitTrustError(msg)
    others = {
        os.fsdecode(item) for item in proc.stdout.split(b"\0") if item and not item.endswith(b"/")
    }
    dir_links: dict[str, bool] = {}
    return tuple(
        sorted(
            rel
            for rel in tracked | others
            if not _is_under_submodule(rel, submodules) and _is_present_file(root, rel, dir_links)
        )
    )


def _index_entry_for_missing(base_dir: Path, rel_path: str) -> str:
    entries = _query_index_entries(base_dir, (rel_path,)).get(os.fsencode(rel_path), ())
    if not entries:
        return "-"
    if any(stage != b"0" for _, _, stage in entries):
        has_submodule = any(mode == _SUBMODULE_MODE for mode, _, _ in entries)
        kind = "Unmerged submodule entry in index" if has_submodule else "Unmerged index entry"
        msg = f"{kind} for {rel_path!r}"
        raise GitTrustError(msg)
    for mode, oid, stage in entries:
        if stage == b"0" and mode == _SUBMODULE_MODE:
            return f"160000:{oid.decode('ascii')}"
    return "-"


def git_worktree_entry(base_dir: Path, rel_path: str, *, file_mode: bool | None = None) -> str:
    """Return `<mode>:<oid>` for `rel_path` in the working tree or index, or `'-'`."""
    ancestors = _proper_ancestors(rel_path)
    if ancestors and (
        _has_symlink_ancestor(base_dir, ancestors) or _has_submodule_ancestor(base_dir, ancestors)
    ):
        return "-"
    target = base_dir / rel_path
    try:
        target_stat = target.lstat()
    except (FileNotFoundError, NotADirectoryError):
        target_stat = None
    if target_stat is not None and stat.S_ISLNK(target_stat.st_mode):
        link_bytes = os.readlink(os.fsencode(target))
        oid = _hash_git_object(
            base_dir, rel_path, ["hash-object", "--no-filters", "--stdin"], link_bytes
        )
        return f"120000:{oid}"
    if target_stat is not None and stat.S_ISREG(target_stat.st_mode):
        oid = _hash_git_object(base_dir, rel_path, ["hash-object", "--", rel_path])
        mode = _regular_file_mode(base_dir, rel_path, target_stat, file_mode=file_mode)
        return f"{mode}:{oid}"
    return _index_entry_for_missing(base_dir, rel_path)
