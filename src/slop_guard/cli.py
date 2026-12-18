"""Command-line interface for slop-guard (`init`, `check`, `approve`, `explain`, `doctor`)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from slop_guard.approval import run_approve
from slop_guard.doctor import run_doctor
from slop_guard.findings import RULE_CATALOG, Finding
from slop_guard.gates import run_optional_gates, validate_gate_args
from slop_guard.git import GitTrustError, git_top_level
from slop_guard.init import apply_init
from slop_guard.ratchet import ENGINE_VERSION, evaluate_check

_REMOVED_FLAGS: tuple[tuple[str, str], ...] = (
    ("--policy-ref", "policy is now read from --base."),
    (
        "--allow-config-changes",
        (
            "--allow-config-changes was removed in 0.3.0. "
            "An owner records approval with `slop-guard approve --base <ref>`."
        ),
    ),
)


_CHECK_DESCRIPTION = (
    "Run structural, shim, and anti-gaming checks. With --base, protected changes require a "
    "matching slop-guard.approval record (a content-bound TOML file tying approval to the exact "
    "protected diff); an owner must run `slop-guard approve --base <ref>` at an interactive "
    "terminal and commit slop-guard.approval."
)
_APPROVE_DESCRIPTION = (
    "Write slop-guard.approval, a content-bound TOML record tying owner approval to the exact "
    "protected diff against --base. Must be run by a person at an interactive terminal, then "
    "committed with the changes."
)


def _is_disallowed_symlink(
    component: Path,
    top: Path | None,
    boundary: Path,
    *,
    allow_repo_symlink: bool,
) -> bool:
    if not component.is_symlink():
        return False
    target = component.resolve()
    parent_resolved = component.parent.resolve()
    parent_top = git_top_level(parent_resolved)
    if parent_top is not None:
        return not (
            allow_repo_symlink
            and top is not None
            and parent_top == top
            and target.is_relative_to(top)
        )
    points_to_allowed_target = target in boundary.parents or (
        top is not None and target.is_relative_to(top)
    )
    return not points_to_allowed_target or parent_resolved.is_relative_to(boundary)


def _root(path: str, *, allow_repo_symlink: bool = False) -> Path:
    cwd = Path.cwd()
    logical = Path(os.environ.get("PWD", ""))
    if logical.is_absolute() and logical.is_dir() and logical.samefile(cwd):
        cwd = logical
    root = cwd / path
    if not root.is_dir():
        msg = f"Expected a directory: {path!r}"
        raise ValueError(msg)
    resolved = root.resolve()
    top = git_top_level(resolved)
    boundary = top or resolved
    component = Path(root.anchor)
    for part in root.parts[1:]:
        component /= part
        if _is_disallowed_symlink(component, top, boundary, allow_repo_symlink=allow_repo_symlink):
            msg = f"Expected a directory without a symlink: {path!r}"
            raise ValueError(msg)
    return resolved


def _cmd_check(args: argparse.Namespace) -> int:
    gate_config = validate_gate_args(
        args.junit, args.min_tests, args.mutmut_results, args.mutmut_min_score
    )
    root = _root(args.path, allow_repo_symlink=True)
    result = evaluate_check(
        root,
        base_ref=args.base,
        protect_configs=args.protect_configs,
    )
    if result.config_changes_allowed:
        roots = result.inferred_roots_added
        disclosure = f"Inferred source roots added: {', '.join(roots)}. " if roots else ""
        print(
            f"Approved by slop-guard.approval: {', '.join(result.config_changes_allowed)}. "
            f"{disclosure}The head policy is in effect for both scans.",
            file=sys.stderr,
        )
    extra_findings: list[Finding] = []
    gate_payload = run_optional_gates(gate_config, extra_findings)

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

    p_check = sub.add_parser(
        "check",
        help="Run structural, shim, and anti-gaming checks.",
        description=_CHECK_DESCRIPTION,
    )
    p_check.add_argument("path", nargs="?", default=".")
    p_check.add_argument(
        "--base", default=None, help="Git ref for differential ratchet and policy source."
    )
    p_check.add_argument(
        "--protect-configs",
        action="store_true",
        help="Fail when protected rubric, lockfile, or workflow paths changed vs --base.",
    )
    _gate_arguments(p_check)
    p_check.add_argument("--json", action="store_true", dest="as_json")

    p_approve = sub.add_parser(
        "approve",
        help="Record owner approval of protected changes in slop-guard.approval.",
        description=_APPROVE_DESCRIPTION,
    )
    p_approve.add_argument("path", nargs="?", default=".")
    p_approve.add_argument(
        "--base",
        required=True,
        help="Git ref to compare protected changes against.",
    )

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


def _cmd_approve(args: argparse.Namespace) -> int:
    return run_approve(_root(args.path, allow_repo_symlink=True), args.base)


def _dispatch(args: argparse.Namespace) -> int:
    handlers = {
        "check": _cmd_check,
        "approve": _cmd_approve,
        "init": _cmd_init,
        "explain": _cmd_explain,
        "doctor": _cmd_doctor,
    }
    return handlers[args.command](args)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `slop-guard`."""
    argv = sys.argv[1:] if argv is None else argv
    for flag, message in _REMOVED_FLAGS:
        if any(arg.partition("=")[0] == flag for arg in argv):
            print(f"slop-guard error: {message}", file=sys.stderr)
            return 2
    args = _build_parser().parse_args(argv)
    try:
        return _dispatch(args)
    except (GitTrustError, ValueError, TypeError, OSError, RecursionError) as exc:
        if getattr(args, "as_json", False):
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"slop-guard error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
