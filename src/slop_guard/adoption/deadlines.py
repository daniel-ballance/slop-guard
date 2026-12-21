"""Compare a declared startup budget with the terminal journeys for the same command."""

import ast

from slop_guard.adoption import startup, terminal
from slop_guard.adoption.inventory import Project
from slop_guard.adoption.invocations import identity, script
from slop_guard.junit_gate import parse_junit

MILLISECONDS = 1_000
MAX_DIGITS = 6


def validate(probe: dict, cases: list[dict]) -> None:
    if "argv" not in probe and "budget_ms" not in probe:
        return
    command = probe.get("argv")
    budget = probe.get("budget_ms")
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(v, str) and v for v in command)
        or type(budget) is not int
        or not probe["slow_ms"] <= budget < probe["defect_ms"]
    ):
        msg = "Declare argv and an integer budget_ms with slow_ms <= budget_ms < defect_ms."
        raise ValueError(msg)
    headroom(command, budget, cases)


def headroom(command: list[str], budget: int, cases: list[dict]) -> None:
    for index, case in enumerate(cases, 1):
        if case["argv"] != command:
            continue
        timeout = terminal.timeout(case)
        if timeout <= budget:
            msg = (
                f"Terminal case {index} has timeout_ms {timeout} for a command with startup "
                f"budget_ms {budget}. Allow the full budget plus terminal overhead."
            )
            raise ValueError(msg)


def _constant(expr: ast.expr, values: dict) -> object:
    match expr:
        case ast.Constant(value):
            return value
        case ast.Name(name):
            return values.get(name)
        case ast.Call(ast.Name("Path" | "str"), [arg]):
            return _constant(arg, values)
        case ast.Call(ast.Attribute(arg, "resolve"), []):
            return _constant(arg, values)
    return None


def _values(tree: ast.Module) -> dict:
    values = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name):
            values[stmt.targets[0].id] = _constant(stmt.value, values)
    return values


def _command(tree: ast.Module, values: dict) -> list[str]:
    calls = []
    for node in ast.walk(tree):
        match node:
            case ast.Call(ast.Attribute(ast.Name("subprocess"), "run"), [ast.List(args), *_]):
                calls.append([_constant(arg, values) for arg in args])
    if len(calls) == 1 and all(isinstance(v, str) for v in calls[0]):
        return [str(v) for v in calls[0]]
    return []


def _nanoseconds(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        match node:
            case ast.Assign(
                [ast.Name("elapsed")],
                ast.BinOp(
                    ast.Call(ast.Attribute(_, "monotonic_ns" | "perf_counter_ns" | "time_ns")),
                    ast.Sub(),
                    _,
                ),
            ):
                return True
    return False


def _budget(tree: ast.Module, values: dict) -> int | None:
    milliseconds = any(
        isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == "elapsed"
        and isinstance(n.value, ast.BinOp)
        and isinstance(n.value.op, ast.Mult)
        and _constant(n.value.right, values) == MILLISECONDS
        for n in ast.walk(tree)
    )
    for node in ast.walk(tree):
        match node:
            case ast.Compare(left, [ast.Gt()], [right]):
                expr = left.body if isinstance(left, ast.IfExp) else left
                limit = _constant(right, values)
                if (
                    isinstance(expr, ast.Name)
                    and expr.id in {"elapsed", "elapsed_ms", "elapsed_ns"}
                    and isinstance(limit, (int, float))
                ):
                    if expr.id == "elapsed_ns" or (expr.id == "elapsed" and _nanoseconds(tree)):
                        return int(limit / startup.NS_PER_MS)
                    return int(
                        limit * (1 if milliseconds or expr.id == "elapsed_ms" else MILLISECONDS)
                    )
    return None


def _custom(tree: ast.Module) -> list[dict]:
    values = _values(tree)
    command = values.get("command")
    if isinstance(command, str):
        for node in ast.walk(tree):
            match node:
                case ast.Assign(
                    [ast.Name("deadline")],
                    ast.BinOp(ast.Call(ast.Attribute(_, "monotonic")), ast.Add(), timeout),
                ):
                    value = _constant(timeout, values)
                    if isinstance(value, (int, float)):
                        return [{"argv": [command], "timeout_ms": int(value * MILLISECONDS)}]
    return []


def _budgets(project: Project, settings: dict) -> list[tuple[list[str], int, str]]:
    probes = [p for p in settings.get("probe", []) if "slow_ms" in p]
    result = [(p["argv"], p["budget_ms"], "declared") for p in probes if "argv" in p]
    result.extend((p["argv"], p["budget_ms"], "declared") for p in startup.cases(settings))
    tree = script(project, settings.get("checks", {}).get("performance", []))
    values = _values(tree) if tree else {}
    args = _command(tree, values) if tree else []
    budget = _budget(tree, values) if tree and args else None
    if budget is not None and not any(args == argv and budget == ms for argv, ms, _ in result):
        result.append((args, budget, "script"))
    result.extend((args, p["slow_ms"], "sample") for p in probes if "argv" not in p)
    return result


def _samples(raw: str) -> dict[str, int]:
    if not raw or "terminal.overhead_ms" not in raw:
        return {}
    samples = {}
    for item in parse_junit(raw).findall("properties/property"):
        name = item.get("name", "")
        if name in {"adoption.terminal.overhead_ms", "challenge.terminal.overhead_ms"}:
            value = item.get("value", "")
            if value.isdecimal() and len(value) <= MAX_DIGITS:
                samples[name.split(".")[0]] = int(value)
    return samples


def compare(project: Project, settings: dict, raw: str = "") -> list[dict]:
    cases = settings.get("terminal", [])
    if not cases and (tree := script(project, settings.get("checks", {}).get("terminal", []))):
        cases = _custom(tree)
    rows = []
    samples = _samples(raw)
    for args, limit, source in _budgets(project, settings) if cases else ():
        for index, case in enumerate(cases, 1):
            argv = case["argv"]
            if args and args != argv and (not identity(args) or identity(args) != identity(argv)):
                continue
            timeout = terminal.timeout(case, samples.get("adoption", 0))
            rows.append(
                {
                    "terminal_case": index if "terminal" in settings else None,
                    "match": "exact" if args == argv else "executable" if args else "unknown",
                    "source": source,
                    "limit_ms": limit,
                    "timeout_ms": timeout,
                    "headroom_ms": timeout - limit,
                }
            )
            if terminal.automatic(case):
                row = rows[-1]
                row["automatic"] = True
                row["overhead_ms"] = samples.get("adoption")
                if "probe_delay_ms" in case and "challenge" in samples:
                    row["challenge_overhead_ms"] = samples["challenge"]
                    row["challenge_timeout_ms"] = terminal.timeout(case, samples["challenge"])
    return rows


def advice(rows: list[dict]) -> list[str]:
    conflicts = [row for row in rows if row["headroom_ms"] <= 0]
    if not conflicts:
        return []
    row = min(conflicts, key=lambda r: r["headroom_ms"])
    target = f"case {row['terminal_case']}" if row["terminal_case"] else "script"
    return [
        (
            f"Possible deadline conflict. Terminal {target} allows {row['timeout_ms']} ms "
            f"against {row['limit_ms']} ms ({row['source']}, {row['match']} match). "
            "Confirm the same startup path, declare argv and budget_ms on the performance "
            "probe and leave terminal overhead. Test a real slow launch near the budget."
        )
    ]


def probe_advice(settings: dict) -> list[str]:
    for probe in settings.get("probe", []):
        if probe["capability"] != "terminal" or "current" not in probe:
            continue
        if any(
            token in probe["current"]
            for token in ("print(", "json.", "console.", "stdout", "stderr", "JSON.")
        ):
            return [
                (
                    "The terminal delay depends on output formatting. Prefer probe_delay_ms on "
                    "one terminal case or inject a custom wait at a stable entry point. Check that "
                    "an equivalent formatting change still passes and a real hang still fails."
                )
            ]
    return []


def precision_advice(project: Project, settings: dict) -> list[str]:
    tree = script(project, settings.get("checks", {}).get("performance", []))
    if tree is None:
        return []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id in {"int", "round"} and any(
            (isinstance(n, ast.Attribute) and n.attr in {"monotonic", "perf_counter", "time"})
            or (isinstance(n, ast.Name) and n.id in {"elapsed", "elapsed_ms", "duration"})
            for n in ast.walk(node)
        ):
            return [
                (
                    "Possible startup rounding. Compare the full duration before converting for "
                    "display. Prefer budget_ms on a terminal case or a startup table. Verify "
                    "a fractional millisecond over the limit fails."
                )
            ]
    return []
