"""Git object-id lookups for commits, index submodules, symlinks, and working-tree files."""

from __future__ import annotations

import os
from pathlib import Path

from slop_guard.git import GitTrustError, run_git_bytes

_LS_TREE_FIELDS = 3
_LS_FILES_STAGE_FIELDS = 3
_SUBMODULE_MODE = b"160000"
_COMMIT_ENTRY_KINDS = frozenset({b"blob", b"commit"})


def git_object_id_at_commit(base_dir: Path, commit_sha: str, rel_path: str) -> str:
    """Return git object id (blob or submodule commit) for `rel_path` at `commit_sha`, or `'-'`."""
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
        if len(parts) == _LS_TREE_FIELDS and parts[1] in _COMMIT_ENTRY_KINDS:
            return parts[2].decode("ascii")
        return "-"
    return "-"


def _submodule_stage_entries(raw_stdout: bytes, target_bytes: bytes) -> list[tuple[bytes, bytes]]:
    matches: list[tuple[bytes, bytes]] = []
    for entry in raw_stdout.split(b"\0"):
        if not entry:
            continue
        header, name = entry.split(b"\t", 1)
        if name != target_bytes:
            continue
        parts = header.split()
        if len(parts) == _LS_FILES_STAGE_FIELDS and parts[0] == _SUBMODULE_MODE:
            matches.append((parts[2], parts[1]))
    return matches


def git_index_submodule_commit(base_dir: Path, rel_path: str) -> str | None:
    """Return index commit id when `rel_path` is a submodule entry in the index, else None."""
    proc = run_git_bytes(
        base_dir, ["--literal-pathspecs", "ls-files", "--stage", "-z", "--", rel_path]
    )
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to inspect index entry for {rel_path!r}: {error}"
        raise GitTrustError(msg)
    matches = _submodule_stage_entries(proc.stdout, os.fsencode(rel_path))
    if not matches:
        return None
    for stage, oid in matches:
        if stage == b"0":
            return oid.decode("ascii")
    msg = f"Unmerged submodule entry in index for {rel_path!r}"
    raise GitTrustError(msg)


def _has_symlink_ancestor(base_dir: Path, rel_path: str) -> bool:
    current = base_dir
    for part in rel_path.split("/")[:-1]:
        if not part:
            continue
        current = current / part
        if current.is_symlink() or not current.is_dir():
            return True
    return False


def git_worktree_object_id(base_dir: Path, rel_path: str) -> str:
    """Return git object id for `rel_path` in the index or working tree, or `'-'` when absent."""
    submodule_oid = git_index_submodule_commit(base_dir, rel_path)
    if submodule_oid is not None:
        return submodule_oid
    if _has_symlink_ancestor(base_dir, rel_path):
        return "-"
    target = base_dir / rel_path
    if target.is_symlink():
        link_bytes = os.readlink(os.fsencode(target))
        proc = run_git_bytes(base_dir, ["hash-object", "--no-filters", "--stdin"], link_bytes)
    elif target.is_file():
        proc = run_git_bytes(base_dir, ["hash-object", "--", rel_path])
    else:
        return "-"
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to hash {rel_path!r}: {error}"
        raise GitTrustError(msg)
    return proc.stdout.decode("ascii").strip()
