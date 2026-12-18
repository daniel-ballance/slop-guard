"""Protected-diff resolution against `slop-guard.approval` and the `approve` command."""

from __future__ import annotations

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
from slop_guard.git import rev_parse_commit
from slop_guard.git_objects import git_object_id_at_commit, git_worktree_object_id

git_blob_id_at_commit = git_object_id_at_commit
git_worktree_blob_id = git_worktree_object_id


@dataclass(frozen=True, slots=True)
class ApproveStreams:
    """Injectable terminal and I/O hooks for `run_approve`."""

    is_tty: Callable[[], bool] | None = None
    prompt: Callable[[str], str] | None = None
    stdout: TextIO | None = None
    stderr: TextIO | None = None


def collect_protected_diff(
    root: Path,
    base_ref: str,
    *,
    base_config: SlopGuardConfig | None = None,
) -> tuple[SlopGuardConfig, TrustScan, tuple[ManifestRow, ...], str]:
    """Compute the full protected diff W, its manifest rows, and its digest."""
    root = root.resolve()
    base_tip = (
        base_config.policy_sha
        if base_config is not None and base_config.policy_sha is not None
        else rev_parse_commit(root, base_ref)
    )
    config = load_config(root, base_ref=base_tip) if base_config is None else base_config
    head = load_config(root, base_files=config.base_files)
    head_trust = inspect_trust(root, head)
    protected = collect_protected_paths(head_trust, base_tip, config, extended=True, head=head)
    rows = tuple(ManifestRow(path=item.path, base=item.base, head=item.head) for item in protected)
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
