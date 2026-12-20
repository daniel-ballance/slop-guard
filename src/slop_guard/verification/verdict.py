"""Reconcile evidence against a freshly computed verification plan."""

import json
import tempfile
from dataclasses import replace
from pathlib import Path

from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.findings import Finding
from slop_guard.gates import GateConfig, run_optional_gates
from slop_guard.git import GitTrustError, resolve_merge_base, rev_parse_commit
from slop_guard.junit_gate import evaluate_junit_xml
from slop_guard.ratchet import RatchetResult, evaluate_check
from slop_guard.requirements import Verification
from slop_guard.verification.coverage import check_coverage
from slop_guard.verification.plan import Plan, PlanOptions, build_plan
from slop_guard.verification.proposal import (
    Additions,
    Classification,
    candidate_policy,
    classification,
    classification_errors,
    with_approved_additions,
)
from slop_guard.verification.runner import collect, receipt_path, replay


def _regressions(plan: Plan, raw: str) -> list[str]:
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("base_sha") != plan["base_sha"]:
        return ["Expected regression evidence from the merge base."]
    failures = data.get("failures")
    if not isinstance(failures, dict):
        return ["Missing base assertion failures."]
    errors = []
    for name, expected in plan["regressions"]:
        failure = failures.get(name)
        if (
            not isinstance(failure, dict)
            or failure.get("kind") != "assertion"
            or (not isinstance(failure.get("message"), str) or expected not in failure["message"])
        ):
            errors.append(f"{name} must fail on the base with assertion {expected!r}.")
    return errors


def _evaluate(
    root: Path,
    folder: Path,
    plan: Plan,
    approved: tuple[str, ...],
) -> tuple[list[str], dict[str, object]]:
    errors: list[str] = []
    observed: dict[str, object] = {}
    for key, names, minimum in (
        ("junit", plan["tests"], plan["min_tests"]),
        ("checks", plan["checks"], 1),
    ):
        report = folder / f"{key}.xml"
        if report.is_file():
            actual: list[str] = []
            summary, findings = evaluate_junit_xml(report, min_tests=minimum, names=actual)
            observed[key] = {**summary.to_dict(), "cases": sorted(actual)}
            errors.extend(f.format() for f in findings)
            errors.extend(
                f"Expected exactly one {key} case named {n!r}."
                for n in names
                if actual.count(n) != 1
            )
    coverage = folder / "coverage.info"
    if coverage.is_file():
        issues, observed["coverage"] = check_coverage(
            root,
            coverage.read_text(),
            plan["lines"],
            branches="branches" in plan["gates"],
        )
        errors.extend(issues)
    red = folder / "regressions.json"
    if red.is_file():
        errors.extend(_regressions(plan, red.read_text()))
    findings: list[Finding] = []
    mutation = folder / "mutation.txt"
    conformance = folder / "conformance.json"
    gates = GateConfig(
        (),
        str(mutation) if mutation.exists() else None,
        plan["mutation_score"],
        str(conformance) if conformance.exists() else None,
    )
    observed.update(
        run_optional_gates(gates, findings, root=root, base=plan["policy_sha"], approved=approved)
    )
    errors.extend(f.format() for f in findings)
    return errors, observed


SKIPPED = (
    "Skipped the runner because this plan cannot pass. "
    "Pass --collect-incomplete to collect reports anyway."
)


def _effective_policy(
    root: Path, config: SlopGuardConfig, approved: tuple[str, ...]
) -> tuple[SlopGuardConfig, Verification | None, Additions]:
    policy_path, head = candidate_policy(root, config)
    if head is None or policy_path not in approved:
        return config, head, {}
    merged, additions = with_approved_additions(config.verification, head)
    return replace(config, verification=merged), head, additions


def _classify(
    plan: Plan, config: SlopGuardConfig, head: Verification | None
) -> Classification | None:
    if not (config.verification.areas and plan["unmapped"]):
        return None
    return classification(plan["unmapped"], plan["policy_sha"], config.verification, head)


def _resolve(
    root: Path, tip: str, opts: PlanOptions
) -> tuple[RatchetResult, SlopGuardConfig, Verification | None, Additions, Plan]:
    result = evaluate_check(root, base_ref=tip, protect_configs=True)
    config, head, additions = _effective_policy(
        root, load_config(root, base_ref=tip), result.config_changes_allowed
    )
    plan = build_plan(root, config, tip, result.base_sha or tip, opts)
    return result, config, head, additions, plan


def _unchanged(root: Path, tip: str, opts: PlanOptions, before: tuple[RatchetResult, Plan]) -> bool:
    """Recheck approval, policy and plan after the runner, which may have edited the tree."""
    result, _, _, _, plan = _resolve(root, tip, opts)
    return (result.to_dict(), plan) == (before[0].to_dict(), before[1])


def verify_change(
    root: Path,
    command: str,
    base: str,
    receipt: str | None,
    options: PlanOptions | None = None,
) -> dict[str, object]:
    opts = options or PlanOptions()
    tip = rev_parse_commit(root, base)
    result, config, head, additions, plan = _resolve(root, tip, opts)
    payload = result.to_dict()
    payload.update(schema_version=1, command=command, plan=plan)
    payload["verification_policy_source"] = "base+approved_additions" if additions else "base"
    if additions:
        payload["approved_additions"] = additions
    errors: list[str] = []
    report = _classify(plan, config, head)
    if report is not None:
        payload["classification"] = report
        errors.extend(classification_errors(report))
    if plan["reports"] and not plan["runner"]:
        errors.append("Configure verification.runner in the reviewed base policy.")
    needs_run = bool(plan["reports"]) or (opts.profile is None and bool(plan["areas"]))
    runnable = bool(plan["runner"]) and needs_run
    if command == "verify" and runnable and report is not None and not opts.collect_incomplete:
        errors.append(SKIPPED)
    elif command != "plan" and runnable:
        path = receipt_path(root, receipt, plan)
        payload["receipt"] = str(path)
        if command == "verify":
            collect(root, path, plan)
            if not _unchanged(root, tip, opts, (result, plan)):
                errors.append("Candidate changed during verification. Rerun verify.")
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            problems, digests = replay(path, plan, folder)
            errors.extend(problems)
            try:
                issues, observed = _evaluate(root, folder, plan, result.config_changes_allowed)
            except (ValueError, SyntaxError) as exc:
                issues, observed = [f"Invalid verification report or source. {exc}"], {}
            errors.extend(issues)
            payload.update(observed=observed, report_sha256=digests)
    payload.update(ok=result.ok and not errors, missing=errors)
    return payload


UNKNOWN = (
    "Could not determine whether this diff leaves files unclassified. "
    "Run `slop-guard plan` after approval to check."
)


def approval_notes(root: Path, base: str) -> list[str]:
    """Tell the owner before approval when the diff cannot classify its own new files."""
    failures = (GitTrustError, OSError, RecursionError, TypeError, ValueError)
    try:
        tip = rev_parse_commit(root, base)
        config = load_config(root, base_ref=tip)
    except failures:
        return []
    if not config.verification.areas:
        return []
    try:
        plan = build_plan(root, config, tip, resolve_merge_base(root, tip))
        head = load_config(root, base_files=config.base_files).verification
    except failures:
        return [UNKNOWN]
    report = _classify(plan, config, head)
    return classification_errors(report) if report is not None else []


def _render_plan_sections(plan: dict[str, object]) -> list[str]:
    rows: list[str] = []
    areas = plan["areas"]
    if isinstance(areas, dict):
        rows.extend(f"{name} ← {', '.join(scope)}" for name, scope in areas.items())
    for key in ("reports", "tests", "checks", "gates"):
        items = plan[key]
        if isinstance(items, list) and items:
            rows.append(f"{key}  " + ", ".join(items))
    scenarios = plan.get("scenarios")
    if isinstance(scenarios, list):
        rows.extend(f"scenario  {item}" for item in scenarios)
    profiles = plan.get("available_profiles")
    if plan.get("profile") is None and isinstance(profiles, dict):
        rows.extend(f"profile {name}  " + ", ".join(checks) for name, checks in profiles.items())
    inactive = plan["inactive_areas"]
    if isinstance(inactive, list) and inactive:
        rows.append("No matching change or dependency  " + ", ".join(inactive))
    return rows


def render(payload: dict[str, object]) -> str:
    plan = payload["plan"]
    if not isinstance(plan, dict):
        raise TypeError
    status = "PLANNED" if payload["command"] == "plan" else "PASS"
    profile = f"  ·  profile {plan['profile']}" if plan.get("profile") else ""
    rows = [
        (
            f"{status if payload['ok'] else 'INCOMPLETE'}  {len(plan['changed'])} changed paths"
            f"  ·  policy {plan['policy_sha'][:10]}  ·  base {plan['base_sha'][:10]}{profile}"
        ),
        *_render_plan_sections(plan),
    ]
    additions = payload.get("approved_additions")
    if isinstance(additions, dict):
        rows.extend(
            f"approved addition  {area}  {key}  "
            + ", ".join(": ".join(item) if isinstance(item, list) else str(item) for item in items)
            for area, added in additions.items()
            for key, items in added.items()
        )
    observed = payload.get("observed")
    if isinstance(observed, dict):
        for name in ("junit", "checks"):
            summary = observed.get(name)
            if isinstance(summary, dict):
                rows.append(
                    f"{name}  {summary['executed']} executed · {summary['skipped']} skipped"
                )
    if not plan["reports"]:
        rows.append("Static checks only. No report requirements matched.")
    for name, spans in plan["lines"].items():
        rows.append(f"coverage  {name}  " + ", ".join(f"{a}-{b}" for a, b in spans))
    for key in ("violations", "missing"):
        issues = payload[key]
        if isinstance(issues, list):
            rows.extend(
                f"FAIL  {item['path']}  {item['message']}"
                if isinstance(item, dict)
                else f"FAIL  {item}"
                for item in issues
            )
    return "\n".join(rows)
