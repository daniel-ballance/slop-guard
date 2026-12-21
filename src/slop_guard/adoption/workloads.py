"""Identify shared work in configured positive checks without running their commands."""

import ast
from collections import defaultdict

from slop_guard.adoption import rules
from slop_guard.adoption.inventory import Project
from slop_guard.adoption.invocations import PYTHON, invocation, script
from slop_guard.adoption.stacks import SUITES, measured

RUNNERS = {s.command[0] for group in SUITES.values() for s in group}


def _delegates(project: Project, args: list[str], path: str) -> bool:
    tree = script(project, args)
    for node in ast.walk(tree) if tree else ():
        match node:
            case ast.Call(ast.Attribute(ast.Name("subprocess"), "run"), [ast.List([_, *tail]), *_]):
                if any(_script_path(arg) == path for arg in tail):
                    return True
    return False


def _script_path(node: ast.expr) -> str:
    match node:
        case ast.Constant(str(value)):
            return value
        case ast.Call(ast.Name("str"), [arg]):
            return _script_path(arg)
        case ast.BinOp(left, ast.Div(), ast.Constant(str(name))):
            return f"{_script_path(left)}/{name}".lstrip("/")
    return ""


def _suite(args: list[str]) -> str | None:
    if args and args[0] in RUNNERS:
        values = [a for a in args[1:] if not a.startswith("-") and a != "run"]
        if not values:
            return args[0]
    return None


def _positive(plan: dict, tasks: dict, settings: dict) -> dict[str, list[str]]:
    commands = {}
    for key in plan["checks"]:
        if key.startswith("challenge.") or key.endswith(".negative"):
            continue
        args = tasks.get("checks", {}).get(key)
        if args == rules.command(plan["engine"], key.removeprefix("adoption.")):
            args = settings.get("checks", {}).get(key.removeprefix("adoption."))
        if isinstance(args, list) and all(isinstance(a, str) for a in args):
            commands["check." + key] = invocation(args)
    return commands


def _reports(
    project: Project, plan: dict, tasks: dict, checks: dict
) -> list[tuple[str, list[str]]]:
    overlaps = []
    for name in plan["reports"]:
        phase = "report." + name
        command = invocation(tasks.get("reports", {}).get(name, []))
        if not command or command[0] not in PYTHON or not command[1:]:
            continue
        target = command[1]
        if target in project.files and target.endswith(".py"):
            for check, args in checks.items():
                if args[1:2] == [target] or _delegates(project, args, target):
                    overlaps.append((f"shared report script {target}", [phase, check]))
    return overlaps


def review(project: Project, plan: dict, tasks: dict, settings: dict, times: dict) -> list[dict]:
    checks = _positive(plan, tasks, settings)
    groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
    overlaps = []
    suite = tasks.get("suite", [])
    runner = _suite(invocation(suite))
    engine = plan["engine"]
    manager = project.manager(engine)
    spec = measured(engine, project.available[engine])
    if (
        manager
        and spec
        and manager.test_script
        and suite
        and suite == spec.run(manager, project.manifests[engine].get("scripts", {}))
    ):
        runner = spec.command[0]
    for phase, args in checks.items():
        if args:
            groups[tuple(args)].append(phase)
        if runner is not None and args[:1] == [runner] and "suite" in times:
            overlaps.append(("same test runner as full suite", ["suite", phase]))
    overlaps.extend(_reports(project, plan, tasks, checks))
    for names in groups.values():
        original = {tuple(tasks["checks"][key.removeprefix("check.")]) for key in names}
        if len(original) > 1:
            overlaps.append(("same positive command", names))
    overlaps.sort(key=lambda row: -sum(times.get(n, 0) for n in row[1] if n != "suite"))
    return [
        {"reason": reason, "phases": names, "seconds": [times.get(n) for n in names]}
        for reason, names in overlaps
    ]


def advice(rows: list[dict]) -> list[str]:
    if not rows:
        return []
    work = []
    for row in rows[:3]:
        labels = [
            name if elapsed is None else f"{name} ({elapsed:.2f}s)"
            for name, elapsed in zip(row["phases"], row["seconds"], strict=True)
        ]
        work.append(f"{row['reason']} in {' and '.join(labels)}")
    return [
        "Review possible repeated work. " + ". ".join(work) + ". Narrow broad reruns or "
        "share one fresh result within this run only. Keep required checks, isolated "
        "challenges and independent assertions."
    ]
