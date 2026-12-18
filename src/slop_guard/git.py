"""Hardened NUL-delimited Git helpers blocking embedded bare-repo and fsmonitor execution."""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

_BATCH_FIELDS = 3
_DIFF_FLAGS: tuple[str, ...] = ("--no-relative", "--ignore-submodules=none", "-O/dev/null")
HARDENED_GIT_FLAGS: tuple[str, ...] = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "safe.bareRepository=explicit",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.sshCommand=false",
    "-c",
    f"core.excludesFile={os.devnull}",
)


class GitTrustError(RuntimeError):
    """Raised when a required git ref, merge-base, or repository invariant fails."""


def _git_env() -> dict[str, str]:
    return {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
    }


def _run_git_text(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *HARDENED_GIT_FLAGS, *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=_git_env(),
    )


def run_git_bytes(
    root: Path, args: list[str], data: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Run git with hardened flags and return raw byte output."""
    return subprocess.run(
        ["git", *HARDENED_GIT_FLAGS, *args],
        cwd=root,
        input=data,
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
    proc = run_git_bytes(root, ["rev-parse", "--show-prefix"])
    return os.fsdecode(proc.stdout.rstrip(b"\n")) if proc.returncode == 0 else ""


def _strip_git_prefix(git_path: str, prefix: str) -> str | None:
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
    proc = run_git_bytes(root, ["cat-file", "blob", spec])
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to read {rel_path!r} at {commit_sha}: {error}"
        raise GitTrustError(msg)
    return proc.stdout.decode()


def list_git_tree_files(root: Path, commit_sha: str) -> tuple[str, ...]:
    """List tracked files in commit_sha relative to root using NUL delimiters."""
    proc = run_git_bytes(root, ["ls-tree", "-r", "--name-only", "-z", commit_sha, "--", "."])
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to list git tree files at {commit_sha}: {error}"
        raise GitTrustError(msg)
    return tuple(os.fsdecode(item) for item in proc.stdout.split(b"\0") if item)


def index_files(root: Path, *, ignored: bool = False) -> set[str]:
    """Limit even worktree-only matches to repository .gitignore files."""
    flags = ["--ignored", "--exclude-per-directory=.gitignore"] if ignored else []
    proc = run_git_bytes(root, ["ls-files", "--cached", "-z", *flags])
    if proc.returncode:
        raise GitTrustError(proc.stderr.decode(errors="replace"))
    return {os.fsdecode(p) for p in proc.stdout.split(b"\0") if p}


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
    proc = run_git_bytes(root, ["diff", *_DIFF_FLAGS, "--name-status", "-M", "-z", base_sha])
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to compute git rename map from {base_sha}: {error}"
        raise GitTrustError(msg)
    tokens = [os.fsdecode(tok) for tok in proc.stdout.split(b"\0")]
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
    """Return (scoped, repo_wide) tracked changes using --no-renames."""
    prefix = _resolve_git_prefix(root)
    args = ["diff", *_DIFF_FLAGS, "--no-renames", "--name-only", "-z", base_sha]
    proc = run_git_bytes(root, args)
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to list changed paths from {base_sha}: {error}"
        raise GitTrustError(msg)
    repo_wide = {os.fsdecode(p) for p in proc.stdout.split(b"\0") if p}
    scoped = {p for path in repo_wide if (p := _strip_git_prefix(path, prefix)) is not None}
    return tuple(sorted(scoped)), tuple(sorted(repo_wide))


def untracked_protected_paths(root: Path, paths: set[str]) -> set[str]:
    """Include explicitly protected paths even inside ignored untracked directories."""
    if not paths:
        return set()
    proc = run_git_bytes(
        root, ["--literal-pathspecs", "ls-files", "--others", "-z", "--", *sorted(paths)]
    )
    if proc.returncode:
        raise GitTrustError(proc.stderr.decode(errors="replace").strip())
    return {os.fsdecode(p) for p in proc.stdout.split(b"\0") if p}


def git_top_level(root: Path) -> Path | None:
    """Return the physical repository root for a working directory."""
    top = run_git_bytes(root, ["rev-parse", "--show-toplevel"])
    return Path(os.fsdecode(top.stdout.rstrip(b"\n"))).resolve() if top.returncode == 0 else None


def _regular_blobs(root: Path, commit: str) -> list[tuple[bytes, Path]]:
    tree = run_git_bytes(root, ["ls-tree", "-rz", commit, "--", "."])
    if tree.returncode:
        raise GitTrustError(tree.stderr.decode(errors="replace"))
    blobs = []
    for entry in tree.stdout.split(b"\0"):
        if not entry:
            continue
        header, name = entry.split(b"\t", 1)
        mode, kind, key = header.split()
        if kind != b"blob" or mode not in {b"100644", b"100755"}:
            continue
        path = Path(os.fsdecode(name))
        if path.is_absolute() or ".." in path.parts or ".git" in path.parts:
            msg = f"Unsafe path in base tree: {name!r}"
            raise GitTrustError(msg)
        blobs.append((key, path))
    return blobs


def export_git_tree(root: Path, commit_sha: str, dest: Path, *, ignores_only: bool = False) -> None:
    """Read regular blobs verbatim, independent of export-ignore and export-subst."""
    blobs = _regular_blobs(root, commit_sha)
    if ignores_only:
        blobs = [(key, path) for key, path in blobs if path.name == ".gitignore"]
    request = b"".join(key + b"\n" for key, _ in blobs)
    proc = run_git_bytes(root, ["cat-file", "--batch"], request)
    if proc.returncode:
        raise GitTrustError(proc.stderr.decode(errors="replace"))
    stream = io.BytesIO(proc.stdout)
    for key, path in blobs:
        header = stream.readline().split()
        if len(header) != _BATCH_FIELDS or header[:2] != [key, b"blob"] or not header[2].isdigit():
            msg = f"Cannot read base blob for {path}"
            raise GitTrustError(msg)
        data = stream.read(int(header[2]))
        if stream.read(1) != b"\n":
            msg = f"Truncated base blob for {path}"
            raise GitTrustError(msg)
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(data)


def _ignore_record(stream: IO[bytes]) -> list[bytes]:
    record = bytearray()
    remaining = 4
    while remaining:
        byte = stream.read(1)
        if not byte:
            msg = "Incomplete git check-ignore response"
            raise GitTrustError(msg)
        remaining -= byte == b"\0"
        record.extend(byte)
    return bytes(record[:-1]).split(b"\0")


def _match_ignore(writer: IO[bytes], reader: IO[bytes], path: str) -> str:
    """Mark every byte as a literal prefix since check-ignore rejects :(literal)."""
    raw = os.fsencode(path)
    literal = f":(prefix:{len(raw)})".encode() + raw
    writer.write(literal + b"\0")
    writer.flush()
    source, _, pattern, echoed = _ignore_record(reader)
    if echoed != literal:
        msg = "Unexpected git check-ignore response"
        raise GitTrustError(msg)
    if not pattern or pattern.startswith(b"!") or Path(os.fsdecode(source)).name != ".gitignore":
        return ""
    return os.fsdecode(source)


@contextmanager
def ignore_matches(
    top: Path, policy_sha: str | None, *, quiet: bool = False
) -> Generator[Callable[[str], bool]]:
    """Use one check-ignore process for all directories and index entries."""
    with tempfile.TemporaryDirectory(prefix="slop-guard-ignores-") as tmp:
        worktree = top if policy_sha is None else Path(tmp)
        if policy_sha is not None:
            export_git_tree(top, policy_sha, worktree / "base", ignores_only=True)
        args = [
            "git",
            *HARDENED_GIT_FLAGS,
            f"--work-tree={worktree}",
            "check-ignore",
            "--stdin",
            "-z",
            "--verbose",
            "--non-matching",
            "--no-index",
        ]
        with subprocess.Popen(
            args,
            cwd=top,
            env={**_git_env(), "GIT_FLUSH": "1"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if quiet else None,
        ) as proc:
            writer, reader = proc.stdin, proc.stdout
            if writer is None or reader is None:
                msg = "Cannot open git check-ignore pipes"
                raise GitTrustError(msg)

            def ignored(rel: str) -> bool:
                if policy_sha is None:
                    return bool(_match_ignore(writer, reader, rel))
                if _match_ignore(writer, reader, f"base/{rel}"):
                    return True
                if not rel.endswith("/"):
                    return False
                ignore = top / rel / ".gitignore"
                if ignore.is_symlink() or not ignore.is_file():
                    return False
                own = f"self/{rel}.gitignore"
                target = worktree / own
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(ignore.read_bytes())
                return _match_ignore(writer, reader, f"self/{rel}") == own

            yield ignored
            writer.close()
            if proc.wait() not in {0, 1}:
                msg = "Failed to check Git ignores"
                raise GitTrustError(msg)
