"""Command-line interface for slop-guard (`init`, `check`, `explain`, `doctor`)."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from slop_guard.config import load_config
from slop_guard.doctor import run_doctor
from slop_guard.findings import RULE_CATALOG, Finding
from slop_guard.gates import evaluate_junit_xml, evaluate_mutmut_output
from slop_guard.git import GitTrustError
from slop_guard.init import apply_init
from slop_guard.ratchet import evaluate_check

__version__ = "0.1.0"


def _check_required_version(required: str | None, policy_path: str | None) -> Finding | None:
    if required is None:
        return None
    spec = (
        SpecifierSet(required)
        if any(c in required for c in "<>=!~")
        else SpecifierSet(f">={required}")
    )
    if Version(__version__) not in spec:
        return Finding(
            rule="engine-version-mismatch",
            path=policy_path or "pyproject.toml",
            line=1,
            blocking=True,
            message=(
                f"Active slop-guard {__version__} does not satisfy policy requirement {required!r}."
            ),
        )
    return None


def _validate_check_bounds(args: argparse.Namespace) -> None:
    reports = args.junit
    if args.min_tests is not None and len(args.min_tests) != len(reports):
        msg = "Supply one --min-tests per --junit report, or omit all floors"
        raise ValueError(msg)
    if args.mutmut_min_score is not None and args.mutmut_results is None:
        msg = "--mutmut-min-score requires --mutmut-results"
        raise ValueError(msg)
    if args.min_tests is None:
        args.min_tests = [1] * len(reports)
    if len({Path(path).resolve() for path in reports}) != len(reports):
        msg = "Repeated --junit reports must use distinct files"
        raise ValueError(msg)
    if len(args.mutmut_results or []) > 1 or len(args.mutmut_min_score or []) > 1:
        msg = "Specify only one mutmut report and threshold per check"
        raise ValueError(msg)
    args.mutmut_min_score = (args.mutmut_min_score or [0.80])[0]
    args.mutmut_results = (args.mutmut_results or [None])[0]
    if any(n < 1 for n in args.min_tests):
        msg = f"--min-tests must be >= 1, got {args.min_tests}"
        raise ValueError(msg)
    score = args.mutmut_min_score
    if math.isnan(score) or score <= 0.0 or score > 1.0:
        msg = f"--mutmut-min-score must be in (0, 1], got {score}"
        raise ValueError(msg)


def _run_optional_gates(
    args: argparse.Namespace,
    extra_findings: list[Finding],
) -> dict[str, object]:
    gate_payload: dict[str, object] = {}
    summaries = {}
    for path, floor in zip(args.junit, args.min_tests, strict=True):
        summary, findings = evaluate_junit_xml(Path(path), min_tests=floor)
        summaries[path] = summary.to_dict()
        extra_findings.extend(findings)
    if len(summaries) == 1:
        gate_payload["junit"] = next(iter(summaries.values()))
    elif summaries:
        gate_payload["junit_reports"] = summaries

    if args.mutmut_results is not None:
        raw_mutmut = Path(args.mutmut_results).read_text(encoding="utf-8")
        mutmut_summary, mutmut_findings = evaluate_mutmut_output(
            raw_mutmut,
            min_score=args.mutmut_min_score,
            report_name=args.mutmut_results,
        )
        gate_payload["mutmut"] = mutmut_summary.to_dict()
        extra_findings.extend(mutmut_findings)
    return gate_payload


def _root(path: str) -> Path:
    root = Path(path)
    if not root.is_dir() or any(p.is_symlink() for p in (root, *root.parents)):
        msg = f"Expected a directory without a symlink: {path!r}"
        raise ValueError(msg)
    return root.resolve()


def _cmd_check(args: argparse.Namespace) -> int:
    _validate_check_bounds(args)
    root = _root(args.path)
    config = load_config(root, policy_ref=args.base if args.policy_ref is None else args.policy_ref)
    version_err = _check_required_version(config.required_version, config.policy_path)
    extra_findings: list[Finding] = [] if version_err is None else [version_err]

    if args.protect_configs and not (args.base and args.base.strip()):
        msg = "--protect-configs requires --base <git-ref> to evaluate diff."
        raise GitTrustError(msg)

    result = evaluate_check(
        root,
        config,
        base_ref=args.base,
        protect_configs=args.protect_configs and not args.allow_config_changes,
    )
    gate_payload = _run_optional_gates(args, extra_findings)

    all_violations = (*extra_findings, *result.violations)
    payload = result.to_dict()
    payload["ok"] = len(all_violations) == 0
    payload["violation_count"] = len(all_violations)
    payload["violations"] = [v.to_dict() for v in all_violations]
    if gate_payload:
        payload["gates"] = gate_payload

    if config.policy_sha is not None and config.policy_path is None:
        guidance = (
            "No Python policy at the trusted ref. Using defaults and ignoring head policy. "
            "For adoption, review a policy-only commit separately and use its trusted SHA "
            "with --policy-ref. Only owners should authorize --allow-config-changes."
        )
        payload["warnings"] = [guidance]
        if not args.as_json:
            print(guidance, file=sys.stderr)
    if args.as_json:
        print(json.dumps(payload, indent=2))
    elif all_violations:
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
    return 0 if not all_violations else 1


def _cmd_init(args: argparse.Namespace) -> int:
    root = _root(args.path)
    actions = apply_init(
        root,
        include_github=args.github,
        dry_run=args.dry_run,
        python_version=args.python_version,
    )
    if args.as_json:
        print(
            json.dumps(
                {
                    "dry_run": args.dry_run,
                    "actions": [{"path": a.rel_path, "kind": a.kind} for a in actions],
                },
                indent=2,
            )
        )
        return 0
    if not actions:
        print("slop-guard init: repository is already configured (no changes needed).")
        return 0
    prefix = "[dry-run] " if args.dry_run else ""
    for action in actions:
        print(f"{prefix}{action.kind}: {action.rel_path}")
    return 0


def _cmd_explain(args: argparse.Namespace) -> int:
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


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor(_root(args.path))
    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0
    print(f"slop-guard {__version__} (Python {report.python_version})")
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


def _gate_arguments(p_check: argparse.ArgumentParser) -> None:
    p_check.add_argument(
        "--junit",
        action="append",
        default=[],
        help="JUnit XML path to gate. Repeat for independent suites.",
    )
    p_check.add_argument(
        "--min-tests",
        type=int,
        action="append",
        help="Repeat once per --junit, in order. Defaults to one per report.",
    )
    p_check.add_argument(
        "--mutmut-results",
        action="append",
        help="Optional file containing `mutmut results --all true` output.",
    )
    p_check.add_argument("--mutmut-min-score", type=float, action="append")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="slop-guard")
    parser.add_argument("--version", action="version", version=f"slop-guard {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Run structural, shim, and anti-gaming checks.")
    p_check.add_argument("path", nargs="?", default=".")
    p_check.add_argument(
        "--base", default=None, help="Git ref for differential ratchet and default policy source."
    )
    p_check.add_argument(
        "--policy-ref",
        default=None,
        help="Immutable git ref from which to read slop-guard.toml, pyproject.toml, waivers.toml.",
    )
    p_check.add_argument(
        "--protect-configs",
        action="store_true",
        help="Fail when protected rubric, lockfile, or workflow paths changed vs --base.",
    )
    p_check.add_argument(
        "--allow-config-changes",
        action="store_true",
        help="Allow modifications to protected paths during a human-reviewed config PR.",
    )
    _gate_arguments(p_check)
    p_check.add_argument("--json", action="store_true", dest="as_json")

    p_init = sub.add_parser("init", help="Idempotently configure a repository for slop-guard.")
    p_init.add_argument("path", nargs="?", default=".")
    p_init.add_argument("--dry-run", action="store_true")
    p_init.add_argument("--github", action="store_true")
    p_init.add_argument(
        "--python-version",
        help="Override Python inferred from .python-version files for the workflow.",
    )
    p_init.add_argument("--json", action="store_true", dest="as_json")

    p_explain = sub.add_parser("explain", help="Explain a rule or list all rules.")
    p_explain.add_argument("rule", nargs="?", default=None)
    p_explain.add_argument("--json", action="store_true", dest="as_json")

    p_doctor = sub.add_parser("doctor", help="Inspect repo layout, roles, and local tools.")
    p_doctor.add_argument("path", nargs="?", default=".")
    p_doctor.add_argument("--json", action="store_true", dest="as_json")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `slop-guard`."""
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "init":
            return _cmd_init(args)
        if args.command == "explain":
            return _cmd_explain(args)
        return _cmd_doctor(args)
    except (GitTrustError, ValueError, TypeError, OSError, RecursionError) as exc:
        if getattr(args, "as_json", False):
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"slop-guard error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
