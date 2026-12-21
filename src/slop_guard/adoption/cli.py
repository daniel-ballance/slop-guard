"""Unified read-only assessment, migration and everyday verification."""

import argparse
import json
import sys
from pathlib import Path
from typing import Never, TypedDict

from slop_guard.adoption import SCHEMA_VERSION, performance
from slop_guard.adoption.assessment import CATALOG, assess
from slop_guard.adoption.engines import Reports, run, run_profile
from slop_guard.adoption.inventory import Project, inspect_project
from slop_guard.adoption.progress import Progress, next_task, progress, summary, task_lines
from slop_guard.adoption.replay import probe_receipts
from slop_guard.adoption.sequence import Sequence, guidance, result
from slop_guard.adoption.setup import Options, apply, propose
from slop_guard.adoption.starter import starter
from slop_guard.cli import resolve_root
from slop_guard.git import GitTrustError
from slop_guard.requirements import known_profiles

COMMANDS = {
    "assess": "Inspect project capabilities and static findings without running project code.",
    "adopt": "Create policy. Use --full for executable adoption and --plan to preview.",
    "resume": "Resume full adoption, run project checks and replay in a clean checkout.",
    "status": "Reconstruct adoption state. Pass --base to replay full receipts.",
    "next": "Show the next task, acceptance test and negative fixture.",
    "audit": "Check current policy and independently replay full receipts.",
    "upgrade": "Update the pin and jobs in an unmodified generated workflow.",
    "new": "Create a small Python, TypeScript or mixed starter in a new directory.",
    "check": "Run static checks for every detected engine.",
    "plan": "Show evidence required for the change.",
    "verify": "Execute project runners. Use an isolated environment.",
    "evidence": "Replay receipts without executing the project.",
}
INPUT_ERROR = 2
DAILY = {"check", "plan", "verify", "evidence"}


class Payload(TypedDict, total=False):
    schema_version: int
    command: str
    ok: bool
    actions: list[dict[str, str]]
    preview: bool
    warnings: list[str]
    engines: tuple[str, ...]
    packages: list[str]
    reports: Reports
    layout: Reports
    capabilities: list[dict[str, object]]
    next: dict[str, object] | None
    adoption: Progress
    stage: str
    milestones: list[str]
    resume: str


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise ValueError(message)


def _target(command: argparse.ArgumentParser, name: str) -> None:
    if name == "new":
        command.add_argument("path")
        for flag in ("python", "ts", "api", "postgres"):
            command.add_argument("--" + flag, action="store_true")
    else:
        command.add_argument("path", nargs="?", default=".")


def _adopt_options(command: argparse.ArgumentParser, name: str) -> None:
    command.add_argument("--plan", "--dry-run", action="store_true")
    command.add_argument("--github", action="store_true")
    command.add_argument("--agents", action="store_true", help="Create AGENTS.md if absent.")
    command.add_argument("--tasks", action="store_true", help="Add the named-check runner.")
    command.add_argument("--owner")
    command.add_argument("--profile", choices=("strict", "integrity"), default="strict")
    if name == "adopt":
        command.add_argument(
            "--full",
            action="store_true",
            help="Run project checks and replay. Use an isolated environment.",
        )


def _parser() -> Parser:
    parser = Parser(prog="guard", description="Use guard python or guard ts for engine options.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, description in COMMANDS.items():
        command = sub.add_parser(name, help=description, description=description)
        _target(command, name)
        command.add_argument("--json", action="store_true")
        if name != "new":
            command.add_argument("--base", help="Git base. Verification defaults to origin/main.")
        if name in {"verify", "evidence", "status", "audit", "next", "adopt", "resume"}:
            command.add_argument("--receipts", type=Path, help="Existing external directory.")
        if name in {"verify", "evidence", "plan"}:
            command.add_argument("--full", action="store_true")
            group = command.add_mutually_exclusive_group()
            group.add_argument(
                "--nightly", action="store_true", help="Full plus named nightly checks."
            )
            group.add_argument("--profile")
        if name not in DAILY and name != "new":
            command.add_argument(
                "--package", action="append", default=[], help="Add a project capability package."
            )
        if name in {"adopt", "resume", "upgrade", "new"}:
            _adopt_options(command, name)
        if name == "audit":
            command.add_argument(
                "--require-complete",
                action="store_true",
                help="Also fail for selected capabilities or shipped interfaces without evidence.",
            )
        if name == "next":
            command.add_argument("--after", choices=[item.id for item in CATALOG])
    return parser


def _daily(project: Project, args: argparse.Namespace) -> tuple[int, Reports]:
    ref = args.base or ("origin/main" if args.command != "check" else None)
    flags = ["--base", ref] if ref is not None else []
    if args.command == "check":
        return run(project, "check", *flags)
    if args.full or args.nightly:
        flags.append("--full")
    if args.profile is not None:
        flags.extend(["--profile", args.profile])
    folder = getattr(args, "receipts", None)
    code, reports = run(project, args.command, *flags, receipts=folder)
    if args.nightly:
        for engine, verification in project.verification.items():
            if "nightly" in known_profiles(verification):
                result, extra = run_profile(project, engine, args.command, flags, folder)
                reports[engine + "/nightly"] = extra
                code = max(code, result)
    return code, reports


def _options(args: argparse.Namespace) -> Options:
    full = args.command == "resume" or getattr(args, "full", False)
    return Options(
        profile=args.profile,
        github=args.github or args.owner is not None,
        owner=args.owner,
        upgrade=args.command == "upgrade",
        starter=args.command == "new",
        agents=args.agents or args.command == "new" or full,
        tasks=args.tasks or full,
        base=getattr(args, "base", None) or "origin/main",
    )


def _new(args: argparse.Namespace) -> Payload:
    root = Path(args.path).absolute()
    packages = set()
    if args.python or not args.ts:
        packages.add("python")
    if args.ts:
        packages.add("ts")
    if args.api:
        packages.add("api")
    if args.postgres:
        packages.add("database")
    changes = starter(root, packages, _options(args))
    return {
        "actions": apply(root, changes, preview=args.plan),
        "warnings": changes.warnings,
        "preview": args.plan,
    }


def _adoption(project: Project, args: argparse.Namespace) -> tuple[int, Payload]:
    if args.command == "adopt" and args.receipts is not None:
        msg = "Use --full with --receipts to execute the adoption workflow."
        raise ValueError(msg)
    reports: Reports = {}
    code = 0
    payload: Payload = {}
    if args.command == "audit" or (
        args.command in {"status", "next"} and (args.base or args.receipts)
    ):
        code, reports = run(
            project,
            "evidence",
            "--full",
            "--base",
            args.base or "origin/main",
            receipts=args.receipts,
        )
        if not code:
            probe_receipts(project, args.base or "origin/main", reports)
        payload["reports"] = reports
    if args.command == "assess" or (args.base and args.command in {"adopt", "upgrade"}):
        flags = ["--base", args.base] if args.base else []
        code, inventory = run(project, "check", *flags)
        payload["reports"] = inventory
        if code == INPUT_ERROR:
            return code, payload
        code, payload["layout"] = run(project, "doctor")
        if code:
            return code, payload
    rows = assess(project, reports)
    if args.command in {"adopt", "upgrade"}:
        changes = propose(project, _options(args))
        actions = apply(project.root, changes, preview=args.plan)
        payload.update(actions=actions, warnings=changes.warnings, preview=args.plan)
        if actions and not args.plan:
            project = inspect_project(project.root, tuple(args.package))
            rows = assess(project, {})
    state = progress(project, rows, reports)
    payload.update(
        packages=sorted(project.packages),
        capabilities=rows,
        adoption=state,
        next=next_task(rows, state, getattr(args, "after", None)),
    )
    if getattr(args, "require_complete", False) and not state["complete"]:
        code = max(code, 1)
    return code, payload


def _sequence(project: Project, args: argparse.Namespace) -> tuple[int, Payload]:
    sequence = Sequence(_options(args), tuple(args.package), args.receipts)
    code, current = sequence.execute(project, preview=args.plan)
    state, task = result(current, sequence)
    if not code and sequence.stage in {"implement", "interfaces"}:
        code = 1
    return code, Payload(
        actions=sequence.actions,
        preview=args.plan,
        warnings=sequence.warnings,
        stage=sequence.stage,
        milestones=sequence.milestones,
        reports=sequence.reports,
        packages=sorted(current.packages),
        adoption=state,
        next=task,
        resume=sequence.resume(current.root),
    )


def _dispatch(args: argparse.Namespace) -> tuple[int, Payload]:
    if args.command == "new":
        return 0, _new(args)
    project = inspect_project(resolve_root(args.path), tuple(getattr(args, "package", [])))
    if args.command == "resume" or (args.command == "adopt" and args.full):
        code, payload = _sequence(project, args)
        if payload.get("actions", []) and not args.plan:
            project = inspect_project(project.root, tuple(args.package))
    elif args.command in DAILY:
        code, reports = _daily(project, args)
        payload = Payload(reports=reports)
    else:
        code, payload = _adoption(project, args)
    payload["engines"] = project.engines
    reports = payload.get("reports", {})
    performance.attach(project, args.command, reports)
    if args.command not in DAILY and (notes := performance.pending(project, reports)):
        payload.setdefault("warnings", []).extend(notes)
    return code, payload


def _report(engine: str, item: dict[str, object]) -> list[str]:
    state = "pass" if item.get("ok") else "incomplete"
    lines = [f"{engine}  {state}  ·  {item.get('grandfathered_count', 0)} grandfathered"]
    lines.extend(performance.summary(item.get("performance")))
    if "error" in item:
        lines.append(str(item["error"]))
    for key in ("violations", "missing", "policy_weakenings", "skipped_conftests"):
        entries = item.get(key, [])
        if isinstance(entries, list):
            for entry in entries:
                text = f"{entry['path']}  {entry['message']}" if isinstance(entry, dict) else entry
                lines.append(f"  {key}  {text}")
    plan = item.get("plan")
    if isinstance(plan, dict):
        sections = ("areas", "tests", "checks", "gates", "reports", "scenarios", "lines")
        lines.extend(f"  {key}  {json.dumps(plan[key])}" for key in sections if plan.get(key))
    return lines


def _render(data: Payload) -> str:
    lines = []
    if (packages := data.get("packages")) is not None:
        lines.append("Packages  " + " · ".join(packages))
    for engine, layout in data.get("layout", {}).items():
        sources = layout.get("source_roots", layout.get("sourceRoots", []))
        tests = layout.get("test_roots", layout.get("testRoots", []))
        lines.append(f"{engine}  sources {sources}  tests {tests}")
        keys = ("warnings", "unscannedCodeFiles", "unsupportedFiles", "error")
        lines.extend(f"  {key}  {layout[key]}" for key in keys if layout.get(key))
    for engine, report in data.get("reports", {}).items():
        lines.extend(_report(engine, report))
    if data["command"] != "next":
        lines.extend(_stages(data))
    for action in data.get("actions", []):
        lines.append(f"{action['kind']}  {action['path']}")
        if "content" in action:
            lines.append(action["content"])
    lines.extend("Review  " + note for note in data.get("warnings", []))
    if "adoption" in data:
        lines.extend(summary(data["adoption"]))
    lines.extend(task_lines(data["command"], data.get("next")))
    if "stage" in data:
        lines.append("Milestones  " + " > ".join(data["milestones"]))
        lines.extend(guidance(data["stage"], data["resume"], data["next"]))
    return "\n".join(lines)


def _stages(data: Payload) -> list[str]:
    lines = []
    stage = ""
    for item in data.get("capabilities", []):
        if not item["selected"] and not item["reason"]:
            continue
        if item["stage"] != stage:
            stage = item["stage"]
            lines.append(f"\n{item['phase']}  {stage}")
        detail = (
            item["reason"] or ", ".join(str(x) for x in item["sources"] if x)
            if isinstance(item["sources"], list)
            else ""
        )
        lines.append(f"  {item['state']:<15} {item['id']:<17} {detail}".rstrip())
        if data.get("preview", False) and item["selected"]:
            lines.append(f"    {item['action']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        parsed = _parser().parse_args(args)
        code, data = _dispatch(parsed)
        data.update(schema_version=SCHEMA_VERSION, command=parsed.command, ok=code == 0)
        output = json.dumps(data, indent=2) if parsed.json else _render(data)
    except (OSError, TypeError, ValueError, GitTrustError, RecursionError) as exc:
        code = 2
        output = (
            json.dumps({"schema_version": SCHEMA_VERSION, "ok": False, "error": str(exc)})
            if "--json" in args
            else f"guard error: {exc}"
        )
    sys.stdout.write(output + "\n")
    return code
