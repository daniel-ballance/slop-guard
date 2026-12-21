import argparse
import json
from pathlib import Path

from slop_guard.doctor import run_doctor
from slop_guard.findings import RULE_CATALOG, Finding
from slop_guard.ratchet import ENGINE_VERSION, RatchetResult


def explain(args: argparse.Namespace) -> int:
    if args.rule is None:
        if args.as_json:
            print(
                json.dumps(
                    {k: v.summary for k, v in sorted(RULE_CATALOG.items())},
                    indent=2,
                )
            )
        else:
            for rule_id, doc in sorted(RULE_CATALOG.items()):
                tag = "blocking" if not doc.grandfatherable else "ratcheted"
                print(f"{rule_id:<34} [{tag}] {doc.summary}")
        return 0

    doc = RULE_CATALOG.get(args.rule)
    if doc is None:
        msg = f"Unknown rule: {args.rule!r}. Run `slop-guard explain` to list rules."
        raise ValueError(msg)
    if args.as_json:
        print(
            json.dumps(
                {
                    "rule": doc.rule,
                    "summary": doc.summary,
                    "why": doc.why,
                    "fix": doc.fix,
                    "grandfatherable": doc.grandfatherable,
                },
                indent=2,
            )
        )
    else:
        print(f"[{doc.rule}] {doc.summary}\n")
        print(f"Why: {doc.why}")
        print(f"Fix: {doc.fix}")
        print(f"Grandfatherable in --base ratchet: {'yes' if doc.grandfatherable else 'no'}")
    return 0


def doctor(args: argparse.Namespace, root: Path) -> int:
    report = run_doctor(root)
    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0
    print(f"slop-guard {ENGINE_VERSION} (Python {report.python_version})")
    print(f"repo:         {report.repo_root} (git={report.is_git_repo})")
    print(f"source_roots: {', '.join(report.source_roots) or '<none>'}")
    print(f"test_roots:   {', '.join(report.test_roots) or '<none>'}")
    print(f"projects:     {', '.join(report.nested_projects) or '<none>'}")
    for warning in report.warnings:
        print(f"warning: {warning}")
    for role, paths in report.optional_roles.items():
        print(f"{role:<13} {', '.join(paths) or '<disabled>'}")
    print(f"waivers:      {report.waiver_count}")
    present = [name for name, loc in sorted(report.available_tools.items()) if loc is not None]
    print(f"tools found:  {', '.join(present)}")
    return 0


def display_check(
    result: RatchetResult,
    all_violations: tuple[Finding, ...],
    payload: dict[str, object],
    gate_payload: dict[str, object],
    *,
    as_json: bool,
) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    if result.policy_weakenings:
        base_tag = f" vs {result.base_sha[:8]}" if result.base_sha is not None else ""
        print(f"Notice  Policy weakened{base_tag} (review in PR):")
        for item in result.policy_weakenings:
            print(f"  - {item}")
    if result.skipped_conftests:
        print("Notice  Skipped excluded norecursedirs conftest.py (review in PR):")
        for item in result.skipped_conftests:
            print(f"  - {item}")
    if gate_payload:
        print("Gates evaluated  " + ", ".join(gate_payload))
    if all_violations:
        if result.base_sha is not None:
            print(
                f"Policy {payload['policy_source']} · base {result.base_sha[:10]}"
                f" · {result.grandfathered_count} grandfathered"
            )
        for item in all_violations:
            print(item.format())
        print(f"\nslop-guard failed with {len(all_violations)} violation(s).")
    else:
        suffix = (
            f" ({result.grandfathered_count} grandfathered, {result.resolved_count} resolved "
            f"vs {result.base_sha[:8]})"
            if result.base_sha is not None
            else ""
        )
        print(f"slop-guard passed: 0 violations{suffix}.")


def error_payload(exc: Exception, *, git: bool) -> dict[str, object]:
    message = str(exc)
    if message.startswith("Unable to resolve git commit ref"):
        code, hint = "unresolved_base", "Fetch the target ref and pass its name or SHA to --base."
    elif git:
        code, hint = "git_error", "Check repository history, the index and the requested ref."
    else:
        code, hint = "invalid_input", "Check command options, paths and policy with doctor."
    return {"schema_version": 1, "ok": False, "error": message, "error_code": code, "hint": hint}
