"""Git-base differential ratchet, 1-to-1 metric ceilings, protected diffs, and waiver expiry."""

from __future__ import annotations

import tempfile
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from slop_guard.approval import resolve_protected_changes
from slop_guard.checks import inspect_trust
from slop_guard.checks.source import SourceChecks
from slop_guard.config import Waiver, load_config
from slop_guard.findings import Finding
from slop_guard.git import (
    GitTrustError,
    export_git_tree,
    git_diff_renames,
    resolve_merge_base,
    rev_parse_commit,
)
from slop_guard.scan import scan_repository

ENGINE_VERSION = "0.3.0"


def _check_required_version(required: str | None, policy_path: str | None) -> Finding | None:
    if required is None:
        return None
    spec = (
        SpecifierSet(required)
        if any(c in required for c in "<>=!~")
        else SpecifierSet(f">={required}")
    )
    if Version(ENGINE_VERSION) not in spec:
        return Finding(
            rule="engine-version-mismatch",
            path=policy_path or "pyproject.toml",
            line=1,
            blocking=True,
            message=(
                f"slop-guard {ENGINE_VERSION} does not satisfy required_version {required!r}."
            ),
        )
    return None


@dataclass(frozen=True, slots=True)
class RatchetResult:
    """Outcome of comparing head findings against merge-base findings."""

    violations: tuple[Finding, ...]
    grandfathered_count: int
    resolved_count: int
    waived_count: int
    base_sha: str | None = None
    policy_sha: str | None = None
    config_changes_allowed: tuple[str, ...] = ()
    inferred_roots_added: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """Return True when zero blocking or new violations exist."""
        return len(self.violations) == 0

    def to_dict(self) -> dict[str, object]:
        """Serialize ratchet evaluation into JSON-friendly dict."""
        return {
            "ok": self.ok,
            "base_sha": self.base_sha,
            "policy_sha": self.policy_sha,
            "policy_source": "head"
            if self.config_changes_allowed
            else ("base" if self.policy_sha is not None else "worktree"),
            "config_changes_allowed": list(self.config_changes_allowed),
            "inferred_roots_added": list(self.inferred_roots_added),
            "violation_count": len(self.violations),
            "grandfathered_count": self.grandfathered_count,
            "resolved_count": self.resolved_count,
            "waived_count": self.waived_count,
            "violations": [v.to_dict() for v in self.violations],
        }


def _path_matches_waiver(finding_path: str, waiver_path: str) -> bool:
    return finding_path == waiver_path or finding_path.startswith(f"{waiver_path}/")


def apply_waivers(
    findings: list[Finding],
    waivers: tuple[Waiver, ...],
    *,
    today: date | None = None,
) -> tuple[list[Finding], int]:
    """Filter non-blocking findings matched by valid waivers and flag expired waivers."""
    current_day = datetime.now(tz=UTC).date() if today is None else today
    expired_findings: list[Finding] = []
    active_waivers: list[Waiver] = []
    for waiver in waivers:
        if waiver.expires <= current_day:
            expired_findings.append(
                Finding(
                    rule="waiver-expired",
                    path="waivers.toml",
                    line=1,
                    fingerprint=f"{waiver.rule}:{waiver.path}:{waiver.expires.isoformat()}",
                    blocking=True,
                    message=(
                        f"Waiver for [{waiver.rule}] on {waiver.path!r} expired on "
                        f"{waiver.expires.isoformat()}. Fix the violation and remove the waiver."
                    ),
                )
            )
        else:
            active_waivers.append(waiver)

    kept: list[Finding] = []
    waived_count = 0
    for item in findings:
        matched = not item.blocking and any(
            w.rule == item.rule and _path_matches_waiver(item.path, w.path) for w in active_waivers
        )
        if matched:
            waived_count += 1
        else:
            kept.append(item)
    return [*expired_findings, *kept], waived_count


@dataclass(slots=True)
class _BaseMetricSlot:
    ceiling: int
    consumed: bool = False
    worsened: bool = False


def _index_base_findings(
    base_findings: list[Finding],
    rename_map: dict[str, str],
) -> tuple[
    dict[tuple[str, str, str, str], list[_BaseMetricSlot]], Counter[tuple[str, str, str, str]]
]:
    base_metrics: dict[tuple[str, str, str, str], list[_BaseMetricSlot]] = {}
    base_counts: Counter[tuple[str, str, str, str]] = Counter()
    for item in base_findings:
        if item.blocking:
            continue
        mapped_path = rename_map.get(item.path, item.path)
        key = item.ratchet_key(mapped_path)
        if item.metric_value is not None:
            base_metrics.setdefault(key, []).append(_BaseMetricSlot(ceiling=item.metric_value))
        else:
            base_counts[key] += 1
    for slots in base_metrics.values():
        slots.sort(key=lambda slot: slot.ceiling)
    return base_metrics, base_counts


def _match_metric_finding(
    item: Finding, metric_value: int, slots: list[_BaseMetricSlot]
) -> Finding | None:
    for slot in slots:
        if not slot.consumed and metric_value <= slot.ceiling:
            slot.consumed = True
            return None
    for slot in slots:
        if not slot.consumed and not slot.worsened:
            slot.worsened = True
            if len(slots) == 1:
                previous = slot.ceiling
                return replace(
                    item,
                    previous=previous,
                    reason="growth",
                    message=(
                        f"{item.message} {previous} → {metric_value} (+{metric_value - previous}). "
                        f"Keep this change at or below {previous}."
                    ),
                )
            break
    return replace(
        item,
        reason="unmatched",
        message=(f"{item.message} No unique unused allowance matched this entity."),
    )


@dataclass(frozen=True, slots=True)
class RatchetOptions:
    """Optional contextual metadata for differential finding comparison."""

    rename_map: dict[str, str] | None = None
    waivers: tuple[Waiver, ...] = ()
    today: date | None = None
    base_sha: str | None = None
    policy_sha: str | None = None
    config_changes_allowed: tuple[str, ...] = ()
    inferred_roots_added: tuple[str, ...] = ()


def diff_findings(
    base_findings: list[Finding],
    head_findings: list[Finding],
    options: RatchetOptions | None = None,
) -> RatchetResult:
    """Compare head findings against base findings with 1-to-1 per-entity metric ceilings."""
    opts = RatchetOptions() if options is None else options
    filtered_head, waived_count = apply_waivers(head_findings, opts.waivers, today=opts.today)
    renames = {} if opts.rename_map is None else opts.rename_map
    filtered_base, _ = apply_waivers(base_findings, opts.waivers, today=opts.today)
    base_metrics, base_counts = _index_base_findings(filtered_base, renames)
    remaining_counts = Counter(base_counts)

    violations: list[Finding] = []
    grandfathered = 0

    for item in filtered_head:
        if item.blocking:
            violations.append(item)
            continue
        key = item.ratchet_key()
        if item.metric_value is not None:
            violation = _match_metric_finding(item, item.metric_value, base_metrics.get(key, []))
            if violation is None:
                grandfathered += 1
            else:
                violations.append(violation)
        elif remaining_counts[key] > 0:
            remaining_counts[key] -= 1
            grandfathered += 1
        else:
            violations.append(item)

    resolved_discrete = sum(remaining_counts.values())
    resolved_metrics = sum(
        1
        for slots in base_metrics.values()
        for slot in slots
        if not slot.consumed and not slot.worsened
    )
    return RatchetResult(
        violations=tuple(violations),
        grandfathered_count=grandfathered,
        resolved_count=resolved_discrete + resolved_metrics,
        waived_count=waived_count,
        base_sha=opts.base_sha,
        policy_sha=opts.policy_sha,
        config_changes_allowed=opts.config_changes_allowed,
        inferred_roots_added=opts.inferred_roots_added,
    )


def _proposed_policy(root: Path, findings: list[Finding]) -> list[Finding]:
    inputs = {"slop-guard.toml", "pyproject.toml", "waivers.toml"}
    if not any(f.path in inputs and f.reason == "protected_change" for f in findings):
        return findings
    try:
        load_config(root)
    except (ValueError, TypeError, OSError, RecursionError) as exc:
        return [
            replace(
                f,
                message=f"Proposed policy is invalid. {exc}. Fix it before owner review.",
                reason="invalid_proposal",
            )
            if f.path in inputs and f.reason == "protected_change"
            else f
            for f in findings
        ]
    return findings


def evaluate_check(
    root: Path,
    *,
    base_ref: str | None = None,
    today: date | None = None,
    protect_configs: bool = False,
) -> RatchetResult:
    """Select one policy for the entire run, including version and waiver checks."""
    if base_ref is None and protect_configs:
        msg = "--protect-configs requires --base"
        raise GitTrustError(msg)
    root = root.resolve()
    base_tip = rev_parse_commit(root, base_ref) if base_ref is not None else None
    config = load_config(root, base_ref=base_tip)
    trust = inspect_trust(root, config)
    allowed: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    findings: list[Finding] = []
    if base_tip is not None:
        config, trust, findings, allowed, added = resolve_protected_changes(
            root, base_tip, config, trust, protect_configs=protect_configs
        )

    findings = _proposed_policy(root, findings)
    if mismatch := _check_required_version(config.required_version, config.policy_path):
        findings.append(mismatch)
    checks = SourceChecks()
    findings.extend(scan_repository(root, config, trust=trust, checks=checks))
    if base_tip is None:
        filtered, waived_count = apply_waivers(findings, config.waivers, today=today)
        return RatchetResult(tuple(filtered), 0, 0, waived_count)

    base_sha = resolve_merge_base(root, base_tip)
    rename_map = git_diff_renames(root, base_sha)
    with tempfile.TemporaryDirectory(prefix="slop-guard-base-") as raw_tmp:
        base_dir = Path(raw_tmp)
        export_git_tree(root, base_sha, base_dir)
        base_findings = scan_repository(base_dir, config, checks=checks)

    return diff_findings(
        base_findings,
        findings,
        RatchetOptions(
            rename_map=rename_map,
            waivers=config.waivers,
            today=today,
            base_sha=base_sha,
            policy_sha=config.policy_sha,
            config_changes_allowed=allowed,
            inferred_roots_added=added,
        ),
    )
