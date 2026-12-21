"""Command-line interface for policy checks, adoption and change verification."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Never

from slop_guard.display import display_check, doctor, error_payload, explain
from slop_guard.findings import Finding
from slop_guard.gates import add_gate_arguments, run_optional_gates, validate_gate_args
from slop_guard.git import GitTrustError, git_top_level
from slop_guard.init import adoption_notes, apply_init
from slop_guard.ratchet import ENGINE_VERSION, evaluate_check
from slop_guard.verification.plan import PlanOptions
from slop_guard.verification.verdict import render, verify_change

_REMOVED_FLAGS: tuple[tuple[str, str], ...] = (
    ("--policy-ref", "--policy-ref was removed. Policy is read from the working tree."),
    (
        "--allow-config-changes",
        "--allow-config-changes was removed. Policy changes no longer block checks.",
    ),
    (
        "--protect-configs",
        (
            "--protect-configs was removed. Guardrail weakenings are reported as non-blocking "
            "notices and reviewed via CODEOWNERS at PR merge."
        ),
    ),
)

_CHECK_DESCRIPTION = (
    "Run structural, shim, and anti-gaming checks. With --base, ratchets debt against the "
    "merge base and surfaces any semantic guardrail weakenings as non-blocking notices."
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


def resolve_root(path: str, *, allow_repo_symlink: bool = False) -> Path:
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
    root = resolve_root(args.path, allow_repo_symlink=True)
    gate_config = validate_gate_args(
        [str(root / path) for path in args.junit],
        args.min_tests,
        [str(root / path) for path in args.mutmut_results] if args.mutmut_results else None,
        args.mutmut_min_score,
        args.conformance_report,
    )
    result = evaluate_check(root, base_ref=args.base)
    extra_findings: list[Finding] = []
    gate_payload = run_optional_gates(gate_config, extra_findings, root=root)

    all_violations = (*extra_findings, *result.violations)
    payload = result.to_dict()
    top = git_top_level(root) if args.base else None
    payload.update(
        schema_version=1,
        engine="python",
        project=root.relative_to(top).as_posix() if top is not None else ".",
    )
    payload["ok"] = len(all_violations) == 0
    payload["violation_count"] = len(all_violations)
    payload["violations"] = [v.to_dict() for v in all_violations]
    if gate_payload:
        payload["gates"] = gate_payload

    display_check(result, all_violations, payload, gate_payload, as_json=args.as_json)
    return 0 if not all_violations else 1


def _cmd_init(args: argparse.Namespace) -> int:
    root = resolve_root(args.path)
    actions = apply_init(
        root,
        include_github=args.github,
        dry_run=args.dry_run,
        python_version=args.python_version,
        profile=args.profile,
    )
    notes = adoption_notes(root, actions)
    if args.as_json:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "warnings": notes,
                    "dry_run": args.dry_run,
                    "actions": [
                        {
                            "path": a.rel_path,
                            "kind": a.kind,
                            **({"allowed_pytest_hooks": a.controls} if a.controls else {}),
                            **({"content": a.content} if args.dry_run else {}),
                            **({"snippet": a.content} if a.kind == "suggest" else {}),
                        }
                        for a in actions
                    ],
                },
                indent=2,
            )
        )
        return 0
    for note in notes:
        print(f"Note  {note}")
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
        if args.dry_run or action.kind == "suggest":
            print(action.content, end="")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise ValueError(message)


def _verification_parser(sub: argparse._SubParsersAction) -> None:
    for command, help_text in (
        ("plan", "Show required evidence from project policy and the current diff."),
        ("verify", "Run the configured runner in the project and validate fresh reports."),
        ("evidence", "Recheck raw reports without running the project."),
    ):
        parser = sub.add_parser(command, help=help_text)
        parser.add_argument("path", nargs="?", default=".")
        parser.add_argument("--base", required=True, action="append")
        parser.add_argument("--full", action="store_true", help="Require all configured areas.")
        parser.add_argument("--profile", action="append", help="Optional verification profile.")
        parser.add_argument("--json", action="store_true", dest="as_json")
        if command != "plan":
            parser.add_argument("--receipt", help="Receipt path relative to the project.")
        if command == "verify":
            parser.add_argument(
                "--collect-incomplete",
                action="store_true",
                help="Run the runner even when unclassified files already block the plan.",
            )


def _build_parser(*, json_errors: bool = False) -> argparse.ArgumentParser:
    parser = (_Parser if json_errors else argparse.ArgumentParser)(prog="slop-guard")
    parser.add_argument("--version", action="version", version=f"slop-guard {ENGINE_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    _verification_parser(sub)
    p_check = sub.add_parser(
        "check",
        help="Run structural, shim, and anti-gaming checks.",
        description=_CHECK_DESCRIPTION,
    )
    p_check.add_argument("path", nargs="?", default=".")
    p_check.add_argument(
        "--base", default=None, help="Git ref for differential debt ratchet and weakening notices."
    )
    add_gate_arguments(p_check)
    p_check.add_argument("--json", action="store_true", dest="as_json")

    p_init = sub.add_parser("init", help="Idempotently configure a repository for slop-guard.")
    p_init.add_argument("path", nargs="?", default=".")
    p_init.add_argument("--dry-run", action="store_true")
    p_init.add_argument("--profile", choices=("strict", "integrity"), default="strict")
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


def _dispatch(args: argparse.Namespace) -> int:
    if args.command in {"plan", "verify", "evidence"}:
        if len(args.base) != 1:
            msg = "Select exactly one --base for verification."
            raise ValueError(msg)
        if args.profile and len(args.profile) > 1:
            msg = "Select at most one --profile for verification."
            raise ValueError(msg)
        payload = verify_change(
            resolve_root(args.path),
            args.command,
            args.base[0],
            getattr(args, "receipt", None),
            PlanOptions(
                full=args.full,
                profile=args.profile[0] if args.profile else None,
                collect_incomplete=getattr(args, "collect_incomplete", False),
            ),
        )
        print(json.dumps(payload, indent=2) if args.as_json else render(payload))
        return 0 if payload["ok"] else 1
    if args.command == "doctor":
        return doctor(args, resolve_root(args.path))
    handlers = {
        "check": _cmd_check,
        "init": _cmd_init,
        "explain": explain,
    }
    return handlers[args.command](args)


def _parse(argv: list[str]) -> argparse.Namespace:
    for flag, message in _REMOVED_FLAGS:
        if any(arg.partition("=")[0] == flag for arg in argv):
            raise ValueError(message)
    return _build_parser(json_errors="--json" in argv).parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `slop-guard`."""
    argv = sys.argv[1:] if argv is None else argv
    try:
        return _dispatch(_parse(argv))
    except (GitTrustError, ValueError, TypeError, OSError, RecursionError) as exc:
        if "--json" in argv:
            print(json.dumps(error_payload(exc, git=isinstance(exc, GitTrustError)), indent=2))
        else:
            print(f"slop-guard error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
