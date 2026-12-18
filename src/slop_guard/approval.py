"""Protected-diff resolution against `slop-guard.approval` and the `approve` command."""

from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TextIO

from slop_guard.approval_record import (
    ApprovalTable,
    ManifestRow,
    compute_digest,
    matches_approval,
    read_approval_table,
    write_approval_record,
)
from slop_guard.checks import (
    TrustScan,
    check_protected_config_changes,
    collect_protected_paths,
    inspect_trust,
)
from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.defaults import APPROVAL_FILENAME
from slop_guard.findings import Finding
from slop_guard.git import GitTrustError, rev_parse_commit, run_git_bytes

_LS_TREE_FIELDS = 3


@dataclass(frozen=True, slots=True)
class ApproveStreams:
    """Injectable terminal and I/O hooks for `run_approve`."""

    is_tty: Callable[[], bool] | None = None
    prompt: Callable[[str], str] | None = None
    stdout: TextIO | None = None
    stderr: TextIO | None = None


def git_blob_id_at_commit(base_dir: Path, commit_sha: str, rel_path: str) -> str:
    """Return the git blob id for `rel_path` at `commit_sha`, or `'-'` when absent."""
    proc = run_git_bytes(
        base_dir, ["--literal-pathspecs", "ls-tree", "-z", commit_sha, "--", rel_path]
    )
    if proc.returncode != 0:
        error = proc.stderr.decode(errors="replace").strip()
        msg = f"Failed to inspect {rel_path!r} at {commit_sha}: {error}"
        raise GitTrustError(msg)
    entries = [entry for entry in proc.stdout.split(b"\0") if entry]
    if not entries:
        return "-"
    header, _ = entries[0].split(b"\t", 1)
    parts = header.split()
    if len(parts) != _LS_TREE_FIELDS or parts[1] != b"blob":
        return "-"
    return parts[2].decode("ascii")


def git_worktree_blob_id(base_dir: Path, rel_path: str) -> str:
    """Return the git blob id for `rel_path` in the working tree, or `'-'` when absent."""
    target = base_dir / rel_path
    if target.is_symlink():
        link_bytes = os.fsencode(target.readlink())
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


def collect_protected_diff(
    root: Path,
    base_ref: str,
    *,
    base_config: SlopGuardConfig | None = None,
) -> tuple[SlopGuardConfig, TrustScan, tuple[ManifestRow, ...], str]:
    """Compute the full protected diff W, its manifest rows, and its digest."""
    base_tip = (
        base_config.policy_sha
        if base_config is not None and base_config.policy_sha is not None
        else rev_parse_commit(root, base_ref)
    )
    config = load_config(root, base_ref=base_tip) if base_config is None else base_config
    head = load_config(root, base_files=config.base_files)
    head_trust = inspect_trust(root, head)
    protected = collect_protected_paths(head_trust, base_tip, config, extended=True, head=head)
    rows = tuple(
        ManifestRow(
            path=item.path,
            base=git_blob_id_at_commit(item.base_dir, base_tip, item.path),
            head=git_worktree_blob_id(item.base_dir, item.path),
        )
        for item in protected
    )
    return head, head_trust, rows, compute_digest(rows)


def _record_finding(reason: str, *, malformed: bool) -> Finding:
    if malformed:
        message = (
            f"Approval record `{APPROVAL_FILENAME}` cannot be read: {reason}. "
            "Fix or remove it, then have an owner run `slop-guard approve --base <ref>` "
            f"at a terminal and commit `{APPROVAL_FILENAME}`."
        )
    else:
        message = (
            f"Approval record `{APPROVAL_FILENAME}` covers different changes. "
            "An owner must review the protected diff, re-run `slop-guard approve --base <ref>` "
            f"at a terminal, and commit `{APPROVAL_FILENAME}`."
        )
    return Finding(
        rule="protected-config-modified",
        path=APPROVAL_FILENAME,
        line=1,
        fingerprint=APPROVAL_FILENAME,
        blocking=True,
        message=message,
    )


def resolve_protected_changes(
    root: Path,
    base_tip: str,
    config: SlopGuardConfig,
    trust: TrustScan,
    *,
    protect_configs: bool,
) -> tuple[SlopGuardConfig, TrustScan, list[Finding], tuple[str, ...], tuple[str, ...]]:
    """Evaluate N against `slop-guard.approval` and return the active policy and findings."""
    n_findings = check_protected_config_changes(trust, base_tip, config, extended=protect_configs)
    if not n_findings:
        return config, trust, [], (), ()

    record = read_approval_table(root, engine="python")
    if record.status == "missing":
        return config, trust, n_findings, (), ()
    if record.status == "malformed" or record.table is None:
        return (
            config,
            trust,
            [*n_findings, _record_finding(record.error or "malformed record", malformed=True)],
            (),
            (),
        )

    head, head_trust, rows, digest = collect_protected_diff(root, base_tip, base_config=config)
    if not rows or not matches_approval(record.table, rows, digest):
        return (
            config,
            trust,
            [*n_findings, _record_finding("", malformed=False)],
            (),
            (),
        )

    allowed = tuple(row.path for row in rows)
    added: tuple[str, ...] = ()
    if head.implicit_sources:
        baseline = set(config.inferred_sources)
        added = tuple(sorted(set(head.source_roots) - baseline))
        head = replace(head, source_roots=tuple(sorted(baseline.union(head.source_roots))))
    return head, head_trust, [], allowed, added


def _default_is_tty() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _prompt_approval(count: int, prompt_fn: Callable[[str], str], out: TextIO) -> bool:
    prompt_text = f'Type "approve" to record approval of these {count} path(s): '
    try:
        reply = prompt_fn(prompt_text)
    except (EOFError, KeyboardInterrupt):
        out.write("Not approved.\n")
        return False
    if reply.strip() != "approve":
        out.write("Not approved.\n")
        return False
    return True


def run_approve(
    root: Path,
    base_ref: str,
    *,
    io: ApproveStreams | None = None,
) -> int:
    """Interactively review W and record owner approval in `<root>/slop-guard.approval`."""
    streams = ApproveStreams() if io is None else io
    out = sys.stdout if streams.stdout is None else streams.stdout
    err = sys.stderr if streams.stderr is None else streams.stderr
    is_tty = _default_is_tty if streams.is_tty is None else streams.is_tty
    prompt_fn = input if streams.prompt is None else streams.prompt

    _, _, rows, digest = collect_protected_diff(root, base_ref)
    if not rows:
        out.write("No protected changes to approve.\n")
        return 0

    out.write(f"Protected changes vs {base_ref}:\n")
    for row in rows:
        out.write(f"  {row.status:<8} {row.path}\n")
    diff_paths = " ".join(shlex.quote(row.path) for row in rows)
    out.write(f"Review with: git diff {shlex.quote(base_ref)} -- {diff_paths}\n")
    out.flush()

    if not is_tty():
        err.write("Approval must be recorded by a person at an interactive terminal.\n")
        return 2
    if not _prompt_approval(len(rows), prompt_fn, out):
        return 1

    table = ApprovalTable(digest=digest, paths=tuple(row.path for row in rows))
    record_path = write_approval_record(root, table, engine="python")
    out.write(f"Wrote {record_path}. Commit {APPROVAL_FILENAME} with your changes.\n")
    return 0
