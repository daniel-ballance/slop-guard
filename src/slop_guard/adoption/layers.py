"""Separate declarations, direct test assertions and measured suite line coverage."""

import ast
import contextlib
import json
from collections.abc import Iterator

from slop_guard.adoption import boundaries
from slop_guard.adoption.interfaces import _reported
from slop_guard.adoption.inventory import Project
from slop_guard.adoption.invocations import invocation
from slop_guard.junit_gate import parse_junit


def _assertions(tree: ast.Module) -> Iterator[tuple[str, str, str]]:
    imports = {
        alias.asname or alias.name: f"{node.module}.{alias.name}"
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and not node.level
        for alias in node.names
    }
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("test"):
            continue
        yield from _function(fn, imports)


def _function(fn: ast.FunctionDef, imports: dict) -> Iterator[tuple[str, str, str]]:
    values = {}
    for stmt in fn.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name):
            values[stmt.targets[0].id] = stmt.value
        match stmt:
            case ast.Assert(ast.Compare(left, [ast.Eq()], [right])):
                expr = values.get(left.id) if isinstance(left, ast.Name) else left
                if (
                    isinstance(expr, ast.Call)
                    and isinstance(expr.func, ast.Name)
                    and expr.func.id in imports
                ):
                    with contextlib.suppress(ValueError, TypeError):
                        yield imports[expr.func.id], _signature(expr, right), fn.name


def _signature(call: ast.Call, expected: ast.expr) -> str:
    args = [ast.literal_eval(arg) for arg in call.args]
    kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
    return json.dumps([args, kwargs, ast.literal_eval(expected)], sort_keys=True)


def _api(project: Project, cases: list[dict], item: dict) -> list[dict]:
    matches: dict[tuple[str, str], list[str]] = {}
    for path, text in boundaries.files(project, "python", tests=True):
        with contextlib.suppress(SyntaxError):
            for name, signature, test in _assertions(ast.parse(text)):
                matches.setdefault((name, signature), []).append(f"{path}::{test}")
    rows = []
    for i, case in enumerate(cases, 1):
        target = f"{case['module']}.{case['function']}"
        signature = json.dumps(
            [case["args"], case.get("kwargs", {}), case["expected"]], sort_keys=True
        )
        rows.append(
            {
                "installed_case": i,
                "target": target,
                "direct_assertions": matches.get((target, signature), []),
                "installed_verified": _reported(item, "contract.library"),
            }
        )
    return rows


def _cli(settings: dict, item: dict) -> list[dict]:
    rows = []
    for i, case in enumerate(settings.get("cli", []), 1):
        matches = [
            j
            for j, t in enumerate(settings.get("terminal", []), 1)
            if invocation(t["argv"]) == [case["command"], *case["args"]]
            and t.get("exit", 0) == case.get("exit", 0)
        ]
        rows.append(
            {
                "installed_case": i,
                "command": case["command"],
                "terminal_cases": matches,
                "installed_verified": _reported(item, "contract.live"),
                "terminal_verified": bool(matches) and _reported(item, "adoption.terminal"),
            }
        )
    return rows


def _coverage(raw: str) -> dict:
    for elem in parse_junit(raw).findall("properties/property") if raw else ():
        if elem.get("name") == "suite.cli":
            return json.loads(elem.get("value", "{}"))
    return {}


def review(project: Project, settings: dict, item: dict, raw: str) -> dict:
    result = {"suite_cli_misses": _coverage(raw)}
    with contextlib.suppress(KeyError, ValueError, TypeError, OSError, RecursionError):
        result["cli"] = _cli(settings, item)
        if cases := settings.get("api"):
            result["api"] = _api(project, cases, item)
    return result


def advice(layers: dict) -> list[str]:
    notes = [
        f"Suite LCOV missed {path} lines {lines[:10]}. Installed and terminal checks "
        "cannot supply suite coverage. Extend a measured CLI example through normal output "
        "and error handling, keeping help and the distinct consumer checks."
        for path, lines in layers.get("suite_cli_misses", {}).items()
        if lines
    ]
    examples = [row["installed_case"] for row in layers.get("api", []) if row["direct_assertions"]]
    journeys = [row["installed_case"] for row in layers.get("cli", []) if row["terminal_cases"]]
    if examples or journeys:
        notes.append(
            f"Installed API examples with matching direct test assertions {examples}. "
            f"Installed CLI examples sharing arguments and exit with terminal cases {journeys}. "
            "Check what each layer asserts before adding another example. Preserve installation, "
            "terminal behavior and suite coverage."
        )
    return notes[:4]
