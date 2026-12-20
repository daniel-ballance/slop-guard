"""Protected-diff resolution against `slop-guard.approval` and the `approve` command."""

from __future__ import annotations

import shlex
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TextIO

from slop_guard.approval_record import (
    ApprovalReadResult,
    ApprovalTable,
    ManifestRow,
    compute_digest,
    matches_approval,
    read_approval_table,
    write_approval_record,
)
from slop_guard.checks import (
    ProtectedPath,
    TrustScan,
    build_protected_findings,
    collect_protected_paths,
    inspect_trust,
)
from slop_guard.config import SlopGuardConfig, is_path_excluded, load_config
from slop_guard.defaults import APPROVAL_FILENAME
from slop_guard.findings import Finding
from slop_guard.git import GitTrustError, rev_parse_commit
from slop_guard.git_objects import git_entry_at_commit, git_visible_files, git_worktree_entry

__all__ = [
    "ApproveStreams",
    "collect_protected_diff",
    "git_entry_at_commit",
    "git_worktree_entry",
    "resolve_protected_changes",
    "run_approve",
]


@dataclass(frozen=True, slots=True)
class ApproveStreams:
    """Injectable terminal and I/O hooks for `run_approve`."""

    is_tty: Callable[[], bool] | None = None
    prompt: Callable[[str], str] | None = None
    stdout: TextIO | None = None
    stderr: TextIO | None = None


def _kind_label(*, is_source: bool, is_test: bool) -> str:
    if is_source and is_test:
        return "source+test"
    if is_source:
        return "source"
    if is_test:
        return "test"
    return "-"


def _root_rows(
    config: SlopGuardConfig,
    head: SlopGuardConfig,
    merged_head: SlopGuardConfig,
) -> tuple[ManifestRow, ...]:
    first_adoption = config.policy_path is None and head.policy_path is not None
    base_sources = (
        frozenset(config.source_roots)
        if head.implicit_sources and not first_adoption
        else frozenset()
    )
    head_sources = frozenset(merged_head.source_roots) if head.implicit_sources else frozenset()
    base_tests = (
        frozenset(config.test_roots) if head.implicit_tests and not first_adoption else frozenset()
    )
    head_tests = frozenset(merged_head.test_roots) if head.implicit_tests else frozenset()
    all_roots = sorted(
        base_sources | head_sources | base_tests | head_tests,
        key=lambda item: item.encode("utf-8"),
    )
    rows: list[ManifestRow] = []
    for rel in all_roots:
        base_kind = _kind_label(is_source=rel in base_sources, is_test=rel in base_tests)
        head_kind = _kind_label(is_source=rel in head_sources, is_test=rel in head_tests)
        if base_kind != head_kind:
            rows.append(ManifestRow(path=f"{rel}/", base=base_kind, head=head_kind))
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class _ApprovedDiff:
    w_head: SlopGuardConfig
    head_trust: TrustScan
    rows: tuple[ManifestRow, ...]
    digest: str
    added: tuple[str, ...]
    visible_files: tuple[str, ...]


def _collect_diff_with_head(
    root: Path,
    base_tip: str,
    config: SlopGuardConfig,
    base_trust: TrustScan,
) -> _ApprovedDiff:
    visible_files = git_visible_files(root)
    w_head = load_config(root, base_files=config.base_files, layout_files=visible_files)
    head_trust = inspect_trust(root, w_head, quiet=True)
    diff_trust = replace(head_trust, untracked=base_trust.untracked | head_trust.untracked)
    protected = collect_protected_paths(diff_trust, base_tip, config, extended=True, head=w_head)
    merged_w_head, added = _approved_head_sources(config, w_head, visible_files)
    file_rows = [ManifestRow(path=item.path, base=item.base, head=item.head) for item in protected]
    root_rows = _root_rows(config, w_head, merged_w_head)
    rows = tuple(sorted((*file_rows, *root_rows), key=lambda row: row.path.encode("utf-8")))
    return _ApprovedDiff(
        w_head=merged_w_head,
        head_trust=head_trust,
        rows=rows,
        digest=compute_digest(rows),
        added=added,
        visible_files=visible_files,
    )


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
    base_trust = inspect_trust(root, config, quiet=True)
    diff = _collect_diff_with_head(root, base_tip, config, base_trust)
    return diff.w_head, diff.head_trust, diff.rows, diff.digest


def _try_collect_approved_diff(
    root: Path,
    base_tip: str,
    config: SlopGuardConfig,
    base_trust: TrustScan,
) -> _ApprovedDiff | None:
    try:
        return _collect_diff_with_head(root, base_tip, config, base_trust)
    except (
        GitTrustError,
        OSError,
        RecursionError,
        UnicodeDecodeError,
        tomllib.TOMLDecodeError,
        TypeError,
        ValueError,
    ):
        return None


def _dir_has_visible_file(
    rel: str, visible_files: tuple[str, ...], excludes: tuple[str, ...]
) -> bool:
    prefix = f"{rel}/"
    return any(p.startswith(prefix) and not is_path_excluded(p, excludes) for p in visible_files)


def _approved_head_sources(
    config: SlopGuardConfig,
    head: SlopGuardConfig,
    visible_files: tuple[str, ...],
) -> tuple[SlopGuardConfig, tuple[str, ...]]:
    if not (config.implicit_sources and head.implicit_sources):
        return head, ()
    existing_baseline = {
        rel
        for rel in config.inferred_sources
        if _dir_has_visible_file(rel, visible_files, head.exclude_paths)
    }
    added = tuple(sorted(set(head.source_roots) - set(config.inferred_sources)))
    merged = replace(head, source_roots=tuple(sorted(existing_baseline.union(head.source_roots))))
    return merged, added


def _approved_scan_policy(
    root: Path, config: SlopGuardConfig, diff: _ApprovedDiff
) -> tuple[SlopGuardConfig, TrustScan]:
    scan_head = load_config(root, base_files=config.base_files)
    merged_scan, _ = _approved_head_sources(config, scan_head, diff.visible_files)
    head_trust = diff.head_trust
    if merged_scan.allowed_tool_configs != diff.w_head.allowed_tool_configs:
        head_trust = inspect_trust(root, merged_scan, quiet=True)
    return merged_scan, head_trust


def _unapproved_findings(
    n_findings: list[Finding],
    record: ApprovalReadResult,
    *,
    compared: bool,
    moved: tuple[str, ...] = (),
) -> list[Finding]:
    if not n_findings or record.status == "missing":
        return n_findings
    if record.status == "malformed":
        return [*n_findings, _record_finding(record.error or "malformed record", malformed=True)]
    if compared and any(f.actor == "owner" for f in n_findings):
        return [*n_findings, _record_finding(", ".join(moved), malformed=False)]
    return n_findings


def _record_finding(reason: str, *, malformed: bool) -> Finding:
    if malformed:
        message = (
            f"Approval record `{APPROVAL_FILENAME}` cannot be read: {reason}. "
            "Fix or remove it, then have an owner run `slop-guard approve --base <ref>` "
            f"at a terminal and commit `{APPROVAL_FILENAME}`."
        )
    else:
        message = (
            f"`{APPROVAL_FILENAME}` records approval of a different set of changes. "
            "It may be left over from an earlier change or predate a later edit. "
            + (f"The base changed {reason} since this branch diverged. " if reason else "")
            + "An owner must review the listed paths, run `slop-guard approve --base <ref>` "
            f"at a terminal to replace it, and commit `{APPROVAL_FILENAME}`."
        )
    return Finding(
        rule="protected-config-modified",
        path=APPROVAL_FILENAME,
        line=1,
        fingerprint=APPROVAL_FILENAME,
        blocking=True,
        message=message,
    )


def _covers_n(rows: tuple[ManifestRow, ...], n_entries: tuple[ProtectedPath, ...]) -> bool:
    by_path = {row.path: (row.base, row.head) for row in rows}
    return all(by_path.get(entry.path) == (entry.base, entry.head) for entry in n_entries)


def resolve_protected_changes(
    root: Path,
    base_tip: str,
    config: SlopGuardConfig,
    trust: TrustScan,
    *,
    protect_configs: bool,
) -> tuple[SlopGuardConfig, TrustScan, list[Finding], tuple[str, ...], tuple[str, ...]]:
    """Evaluate N and W against `slop-guard.approval` and return the active policy and findings."""
    root = root.resolve()
    n_entries = collect_protected_paths(trust, base_tip, config, extended=protect_configs)
    n_findings = build_protected_findings(root, config, n_entries)
    n_paths = frozenset(entry.path for entry in n_entries)
    record = read_approval_table(root, engine="python")
    compared = False
    if record.status == "ok" and record.table is not None:
        candidate = _try_collect_approved_diff(root, base_tip, config, trust)
        if candidate is not None:
            compared = True
            if (
                candidate.rows
                and _covers_n(candidate.rows, n_entries)
                and matches_approval(
                    record.table, candidate.rows, candidate.digest, required_paths=n_paths
                )
            ):
                allowed = tuple(row.path for row in candidate.rows)
                scan_head, head_trust = _approved_scan_policy(root, config, candidate)
                return scan_head, head_trust, [], allowed, candidate.added
    moved = tuple(entry.path for entry in n_entries if entry.base_moved)
    stale = _unapproved_findings(n_findings, record, compared=compared, moved=moved)
    return config, trust, stale, (), ()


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
    resolved_root = root.resolve()
    streams = ApproveStreams() if io is None else io
    out = sys.stdout if streams.stdout is None else streams.stdout
    err = sys.stderr if streams.stderr is None else streams.stderr
    is_tty = _default_is_tty if streams.is_tty is None else streams.is_tty
    prompt_fn = input if streams.prompt is None else streams.prompt

    _, _, rows, digest = collect_protected_diff(resolved_root, base_ref)
    if not rows:
        out.write("No protected changes to approve.\n")
        return 0

    out.write(f"Protected changes vs {base_ref}:\n")
    for row in rows:
        out.write(f"  {row.status:<8}  {row.display_target}\n")
    file_rows = [row for row in rows if not row.is_root]
    if file_rows:
        diff_paths = " ".join(shlex.quote(row.path) for row in file_rows)
        out.write(
            f"Review with: git --literal-pathspecs -C {shlex.quote(str(resolved_root))} "
            f"diff --no-relative --ignore-submodules=none {shlex.quote(base_ref)} -- {diff_paths}\n"
        )
        out.write("Read any untracked files directly. Git diff omits them.\n")
    out.flush()

    if not is_tty():
        err.write("Approval must be recorded by a person at an interactive terminal.\n")
        return 2
    if not _prompt_approval(len(rows), prompt_fn, out):
        return 1

    table = ApprovalTable(digest=digest, paths=tuple(row.path for row in rows))
    record_path = write_approval_record(resolved_root, table, engine="python")
    out.write(f"Wrote {record_path}. Commit {APPROVAL_FILENAME} with your changes.\n")
    return 0
