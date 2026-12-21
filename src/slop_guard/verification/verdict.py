"""Reconcile evidence against a freshly computed verification plan."""

import json
import tempfile
from pathlib import Path

from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.findings import Finding
from slop_guard.gates import GateConfig, run_optional_gates
from slop_guard.git import rev_parse_commit
from slop_guard.junit_gate import evaluate_junit_xml
from slop_guard.ratchet import RatchetResult, evaluate_check
from slop_guard.scan import _collect_source_files
from slop_guard.verification.coverage import check_coverage
from slop_guard.verification.plan import Plan, PlanOptions, build_plan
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
    root: Path, folder: Path, plan: Plan, sample: set[str]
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
            sample=sample,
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
    observed.update(run_optional_gates(gates, findings, root=root))
    errors.extend(f.format() for f in findings)
    return errors, observed


SKIPPED = (
    "Skipped the runner because this plan cannot pass. "
    "Pass --collect-incomplete to collect reports anyway."
)


def _resolve(
    root: Path, tip: str, opts: PlanOptions
) -> tuple[RatchetResult, SlopGuardConfig, Plan, set[str]]:
    result = evaluate_check(root, base_ref=tip)
    config = load_config(root)
    plan = build_plan(root, config, tip, result.base_sha or tip, opts)
    sample = set()
    if opts.full and opts.profile is None and not plan["lines"]:
        _, files = _collect_source_files(root, config)
        sample = {p.relative_to(root).as_posix() for p in files if p.suffix == ".py"}
        if sample:
            plan["reports"] = sorted([*plan["reports"], "coverage.info"])
    return result, config, plan, sample


def _unchanged(root: Path, tip: str, opts: PlanOptions, before: tuple[RatchetResult, Plan]) -> bool:
    """Recheck static checks and plan after the runner, which may have edited the tree."""
    result, _, plan, _ = _resolve(root, tip, opts)
    return (result.to_dict(), plan) == (before[0].to_dict(), before[1])


def _unmapped_errors(config: SlopGuardConfig, plan: Plan) -> list[str]:
    if not (config.verification.areas and plan["unmapped"]):
        return []
    policy_file = config.policy_path or "slop-guard.toml"
    files = ", ".join(plan["unmapped"])
    return [
        (
            f"Unmapped production file(s): {files}. Add them to a verification area in "
            f"{policy_file} (or keep a baseline area over the source root)."
        )
    ]


def verify_change(
    root: Path,
    command: str,
    base: str,
    receipt: str | None,
    options: PlanOptions | None = None,
) -> dict[str, object]:
    opts = options or PlanOptions()
    tip = rev_parse_commit(root, base)
    result, config, plan, sample = _resolve(root, tip, opts)
    payload = result.to_dict()
    payload.update(schema_version=1, command=command, plan=plan)
    errors = _unmapped_errors(config, plan)
    if plan["reports"] and not plan["runner"]:
        errors.append("Configure verification.runner in the project policy.")
    needs_run = bool(plan["reports"]) or (opts.profile is None and bool(plan["areas"]))
    runnable = bool(plan["runner"]) and needs_run
    if command == "verify" and runnable and errors and not opts.collect_incomplete:
        errors.append(SKIPPED)
    elif command != "plan" and runnable:
        path = receipt_path(root, receipt, plan)
        payload["receipt"] = str(path)
        if command == "verify":
            payload["runner_seconds"] = collect(root, path, plan)
            if not _unchanged(root, tip, opts, (result, plan)):
                errors.append("Candidate changed during verification. Rerun verify.")
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            problems, digests = replay(path, plan, folder)
            errors.extend(problems)
            try:
                issues, observed = _evaluate(root, folder, plan, sample)
            except (ValueError, SyntaxError) as exc:
                issues, observed = [f"Invalid verification report or source. {exc}"], {}
            errors.extend(issues)
            payload.update(observed=observed, report_sha256=digests)
    payload.update(ok=result.ok and not errors, missing=errors)
    return payload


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
            f"  ·  base {plan['base_sha'][:10]}{profile}"
        ),
        *_render_plan_sections(plan),
    ]
    weakenings = payload.get("policy_weakenings")
    if isinstance(weakenings, list) and weakenings:
        rows.append("Notice  Policy weakened vs base (review in PR):")
        rows.extend(f"  - {item}" for item in weakenings)
    skipped_conftests = payload.get("skipped_conftests")
    if isinstance(skipped_conftests, list) and skipped_conftests:
        rows.append("Notice  Skipped excluded norecursedirs conftest.py (review in PR):")
        rows.extend(f"  - {item}" for item in skipped_conftests)
    rows.extend(_observations(payload))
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


def _observations(payload: dict[str, object]) -> list[str]:
    rows = []
    observed = payload.get("observed")
    if "runner_seconds" in payload:
        rows.append(f"Runner  {payload['runner_seconds']}s")
    if isinstance(observed, dict):
        for name in ("junit", "checks"):
            summary = observed.get(name)
            if isinstance(summary, dict):
                rows.append(
                    f"{name}  {summary['executed']} executed · {summary['skipped']} skipped"
                )
    return rows
