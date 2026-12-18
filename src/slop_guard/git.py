"""Hardened NUL-delimited Git helpers blocking embedded bare-repo and fsmonitor execution."""

from __future__ import annotations

import io
import os
import subprocess
import tarfile
from pathlib import Path

HARDENED_GIT_FLAGS: tuple[str, ...] = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "safe.bareRepository=explicit",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.sshCommand=false",
)


class GitTrustError(RuntimeError):
    """Raised when a required git ref, merge-base, or repository invariant fails."""


def _git_env() -> dict[str, str]:
    return {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0"}


def _run_git_text(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *HARDENED_GIT_FLAGS, *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=_git_env(),
    )


def _run_git_bytes(root: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *HARDENED_GIT_FLAGS, *args],
        cwd=root,
        capture_output=True,
        check=False,
        env=_git_env(),
    )


def is_git_repo(root: Path) -> bool:
    """Return True when root is inside a git work tree."""
    proc = _run_git_text(root, ["rev-parse", "--is-inside-work-tree"])
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def rev_parse_commit(root: Path, ref: str) -> str:
    """Resolve ref to a verified commit SHA, raising GitTrustError on invalid/unknown refs."""
    trimmed = ref.strip()
    if not trimmed or trimmed.startswith("-"):
        msg = f"Invalid git ref: {ref!r}"
        raise GitTrustError(msg)
    proc = _run_git_text(
        root,
        ["rev-parse", "--verify", "--end-of-options", f"{trimmed}^{{commit}}"],
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        msg = f"Unable to resolve git commit ref {ref!r}: {proc.stderr.strip()}"
        raise GitTrustError(msg)
    return proc.stdout.strip()


def resolve_merge_base(root: Path, base_ref: str) -> str:
    """Compute git merge-base between base_ref and HEAD, failing closed on shallow history."""
    base_commit = rev_parse_commit(root, base_ref)
    head_commit = rev_parse_commit(root, "HEAD")
    proc = _run_git_text(root, ["merge-base", base_commit, head_commit])
    if proc.returncode != 0 or not proc.stdout.strip():
        msg = (
            f"Unable to compute git merge-base between {base_ref} ({base_commit[:8]}) and HEAD. "
            "Fetch full history (fetch-depth: 0)."
        )
        raise GitTrustError(msg)
    return proc.stdout.strip()


def _resolve_git_prefix(root: Path) -> str:
    proc = _run_git_text(root, ["rev-parse", "--show-prefix"])
    if proc.returncode != 0:
        return ""
    raw = proc.stdout.strip()
    if not raw:
        return ""
    return raw if raw.endswith("/") else f"{raw}/"


def _strip_git_prefix(git_path: str, prefix: str) -> str | None:
    if not prefix:
        return git_path
    return git_path[len(prefix) :] if git_path.startswith(prefix) else None


def git_show_optional_at_commit(root: Path, commit_sha: str, rel_path: str) -> str | None:
    """Read a file from a verified commit SHA, returning None only when absent in that tree."""
    prefix = _resolve_git_prefix(root)
    spec = f"{commit_sha}:{prefix}{rel_path}"
    mode = _run_git_text(root, ["ls-tree", commit_sha, "--", rel_path])
    if mode.returncode:
        msg = f"Unable to read {rel_path!r} at {commit_sha}: {mode.stderr.strip()}"
        raise GitTrustError(msg)
    if not mode.stdout:
        return None
    if not mode.stdout.startswith("100"):
        msg = f"Policy {rel_path!r} at {commit_sha} must be a regular file"
        raise GitTrustError(msg)
    proc = _run_git_bytes(root, ["cat-file", "blob", spec])
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to read {rel_path!r} at {commit_sha}: {error}"
        raise GitTrustError(msg)
    return proc.stdout.decode()


def list_git_tree_files(root: Path, commit_sha: str) -> tuple[str, ...]:
    """List tracked files in commit_sha relative to root using NUL delimiters."""
    proc = _run_git_text(root, ["ls-tree", "-r", "--name-only", "-z", commit_sha, "--", "."])
    if proc.returncode != 0:
        msg = f"Failed to list git tree files at {commit_sha}: {proc.stderr.strip()}"
        raise GitTrustError(msg)
    return tuple(item for item in proc.stdout.split("\0") if item)


def list_tracked_gitignored_files(root: Path) -> tuple[str, ...]:
    """List tracked files under root that are simultaneously matched by .gitignore."""
    if not is_git_repo(root):
        return ()
    proc = _run_git_text(root, ["ls-files", "-c", "-i", "--exclude-standard", "-z"])
    if proc.returncode != 0:
        msg = f"Failed to list ignored files: {proc.stderr.strip()}"
        raise GitTrustError(msg)
    return tuple(item for item in proc.stdout.split("\0") if item)


def _record_rename(
    old_raw: str,
    new_raw: str,
    prefix: str,
    renames: dict[str, str],
) -> None:
    old_rel = _strip_git_prefix(old_raw, prefix)
    new_rel = _strip_git_prefix(new_raw, prefix)
    if old_rel is not None and new_rel is not None and old_rel and new_rel:
        renames[old_rel] = new_rel


def git_diff_renames(root: Path, base_sha: str) -> dict[str, str]:
    """Map renamed base paths to head paths relative to root using NUL-delimited git diff -M."""
    prefix = _resolve_git_prefix(root)
    proc = _run_git_text(root, ["diff", "--name-status", "-M", "-z", base_sha])
    if proc.returncode != 0:
        msg = f"Failed to compute git rename map from {base_sha}: {proc.stderr.strip()}"
        raise GitTrustError(msg)
    tokens = proc.stdout.split("\0")
    renames: dict[str, str] = {}
    idx = 0
    while idx < len(tokens):
        status = tokens[idx]
        idx += 1
        if not status:
            continue
        if status.startswith(("R", "C")):
            if status.startswith("R") and idx + 1 < len(tokens):
                _record_rename(tokens[idx], tokens[idx + 1], prefix, renames)
            idx += 2
            continue
        idx += 1
    return renames


def git_diff_changed_paths(root: Path, base_sha: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (scoped, repo_wide) changed and untracked paths using --no-renames."""
    prefix = _resolve_git_prefix(root)
    proc = _run_git_text(root, ["diff", "--no-renames", "--name-only", "-z", base_sha])
    if proc.returncode != 0:
        msg = f"Failed to list changed paths from {base_sha}: {proc.stderr.strip()}"
        raise GitTrustError(msg)
    untracked = _run_git_text(root, ["ls-files", "--others", "--exclude-standard", "-z"])
    scoped: set[str] = set()
    repo_wide: set[str] = set()
    for item in proc.stdout.split("\0"):
        if not item:
            continue
        repo_wide.add(item)
        stripped = _strip_git_prefix(item, prefix)
        if stripped is not None and stripped:
            scoped.add(stripped)
    if untracked.returncode:
        msg = f"Unable to list untracked files: {untracked.stderr.strip()}"
        raise GitTrustError(msg)
    for item in untracked.stdout.split("\0"):
        if item:
            scoped.add(item)
            repo_wide.add(f"{prefix}{item}")
    return tuple(sorted(scoped)), tuple(sorted(repo_wide))


def export_git_tree(root: Path, commit_sha: str, dest: Path) -> None:
    """Export the commit tree scoped to root into dest using safe tar extraction."""
    prefix = _resolve_git_prefix(root).rstrip("/")
    tree_spec = f"{commit_sha}:{prefix}" if prefix else commit_sha
    top = _run_git_text(root, ["rev-parse", "--show-toplevel"])
    if top.returncode:
        msg = f"Unable to locate git root: {top.stderr.strip()}"
        raise GitTrustError(msg)
    proc = _run_git_bytes(Path(top.stdout.rstrip("\n")), ["archive", "--format=tar", tree_spec])
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        msg = f"Failed to export git tree {tree_spec}: {err}"
        raise GitTrustError(msg)
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as archive:
        archive.extractall(path=dest, members=(m for m in archive if not m.issym()), filter="data")
