"""Command-line interface for slop-guard (`init`, `check`, `explain`, `doctor`)."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

from slop_guard.doctor import run_doctor
from slop_guard.findings import RULE_CATALOG, Finding
from slop_guard.gates import evaluate_junit_xml, evaluate_mutmut_output
from slop_guard.git import GitTrustError, git_top_level
from slop_guard.init import apply_init
from slop_guard.ratchet import ENGINE_VERSION, evaluate_check


def _report_identity(path: str) -> tuple[int, int]:
    report = Path(path)
    if not report.is_file():
        msg = f"Expected a regular report file, got {path!r}"
        raise ValueError(msg)
    info = report.stat()
    return info.st_dev, info.st_ino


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
    if len({_report_identity(path) for path in reports}) != len(reports):
        msg = "Repeated --junit reports must use distinct files"
        raise ValueError(msg)
    if len(args.mutmut_results or []) > 1 or len(args.mutmut_min_score or []) > 1:
        msg = "Specify only one mutmut report and threshold per check"
        raise ValueError(msg)
    args.mutmut_min_score = (args.mutmut_min_score or [0.80])[0]
    args.mutmut_results = (args.mutmut_results or [None])[0]
    if args.mutmut_results is not None:
        _report_identity(args.mutmut_results)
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
    cwd = Path.cwd()
    logical = Path(os.environ.get("PWD", ""))
    if logical.is_absolute() and logical.is_dir() and logical.samefile(cwd):
        cwd = logical
    root = cwd / path
    if not root.is_dir():
        msg = f"Expected a directory: {path!r}"
        raise ValueError(msg)
    boundary = git_top_level(root) or root.resolve()
    component = Path(root.anchor)
    for part in root.parts[1:]:
        component /= part
        if component.is_symlink() and (
            component.resolve() not in boundary.parents
            or component.parent.resolve().is_relative_to(boundary)
            or any((ancestor / ".git").exists() for ancestor in component.parents)
        ):
            msg = f"Expected a directory without a symlink: {path!r}"
            raise ValueError(msg)
    return root.resolve()


def _cmd_check(args: argparse.Namespace) -> int:
    _validate_check_bounds(args)
    root = _root(args.path)
    result = evaluate_check(
        root,
        base_ref=args.base,
        protect_configs=args.protect_configs,
        allow_config_changes=args.allow_config_changes,
    )
    if result.config_changes_allowed:
        roots = result.inferred_roots_added
        disclosure = f"Inferred source roots added: {', '.join(roots)}. " if roots else ""
        print(
            f"Approved changes vs --base: {', '.join(result.config_changes_allowed)}. "
            f"{disclosure}The head policy is in effect for both scans.",
            file=sys.stderr,
        )
    extra_findings: list[Finding] = []
    gate_payload = _run_optional_gates(args, extra_findings)

    all_violations = (*extra_findings, *result.violations)
    payload = result.to_dict()
    payload["ok"] = len(all_violations) == 0
    payload["violation_count"] = len(all_violations)
    payload["violations"] = [v.to_dict() for v in all_violations]
    if gate_payload:
        payload["gates"] = gate_payload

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
                    "actions": [
                        {
                            "path": a.rel_path,
                            "kind": a.kind,
                            **({"allowed_pytest_hooks": a.controls} if a.controls else {}),
                            **({"snippet": a.content} if a.kind == "suggest" else {}),
                        }
                        for a in actions
                    ],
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
        if action.controls:
            print(
                f"{prefix}Owner review required for allowed_pytest_hooks = "
                f"{json.dumps(action.controls)}"
            )
        if action.kind == "suggest":
            print(action.content, end="")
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
    parser.add_argument("--version", action="version", version=f"slop-guard {ENGINE_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Run structural, shim, and anti-gaming checks.")
    p_check.add_argument("path", nargs="?", default=".")
    p_check.add_argument(
        "--base", default=None, help="Git ref for differential ratchet and policy source."
    )
    p_check.add_argument(
        "--protect-configs",
        action="store_true",
        help="Fail when protected rubric, lockfile, or workflow paths changed vs --base.",
    )
    p_check.add_argument(
        "--allow-config-changes",
        action="store_true",
        help="Report and approve the full protected diff, including locks and tool configs.",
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
    argv = sys.argv[1:] if argv is None else argv
    if any(arg.partition("=")[0] == "--policy-ref" for arg in argv):
        print("slop-guard error: policy is now read from --base.", file=sys.stderr)
        return 2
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
