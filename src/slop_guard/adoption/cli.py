"""Unified read-only assessment, migration and everyday verification."""

import argparse
import json
import sys
from pathlib import Path
from typing import TypedDict

from slop_guard.adoption import SCHEMA_VERSION, audit, performance, rule_runner
from slop_guard.adoption.arguments import DAILY, build_parser
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.engines import Reports, run, run_profile
from slop_guard.adoption.inventory import Project, inspect_project
from slop_guard.adoption.migrate import apply_migration, plan_migration
from slop_guard.adoption.progress import Progress, next_task, progress, summary, task_lines
from slop_guard.adoption.replay import probe_receipts
from slop_guard.adoption.sequence import Sequence, guidance, result
from slop_guard.adoption.setup import Options, apply, propose
from slop_guard.adoption.starter import starter
from slop_guard.cli import resolve_root
from slop_guard.git import GitTrustError
from slop_guard.requirements import known_profiles

INPUT_ERROR = 2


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
    packages = {flag for flag in ("ts", "api") if getattr(args, flag)}
    if args.python or not args.ts:
        packages.add("python")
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
        base = args.base or "origin/main"
        code, reports = run(project, "evidence", "--full", "--base", base, receipts=args.receipts)
        if not code:
            probe_receipts(project, base, reports)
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
    payload.update(packages=sorted(project.packages), capabilities=rows, adoption=state)
    payload["next"] = next_task(rows, state, getattr(args, "after", None))
    code = audit.exit_code(args, state, code)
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


def _migrate(project: Project, args: argparse.Namespace) -> Payload:
    changes = plan_migration(project, tasks=args.tasks)
    return {
        "actions": apply_migration(project.root, changes, preview=args.plan),
        "warnings": changes.warnings,
        "preview": args.plan,
    }


def _dispatch(args: argparse.Namespace) -> tuple[int, Payload]:
    if args.command == "new":
        return 0, _new(args)
    project = inspect_project(resolve_root(args.path), tuple(getattr(args, "package", [])))
    if args.command == "migrate":
        payload = _migrate(project, args)
        if payload.get("actions", []) and not args.plan:
            project = inspect_project(project.root)
        payload["engines"] = project.engines
        return 0, payload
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
    if args and args[0] == "rules":
        return rule_runner.main(args[1:])
    try:
        parsed = build_parser().parse_args(args)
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
