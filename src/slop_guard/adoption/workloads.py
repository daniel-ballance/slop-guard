"""Identify shared work in configured positive checks without running their commands."""

import ast
import re
from collections import defaultdict
from pathlib import PurePosixPath

from slop_guard.adoption import rules
from slop_guard.adoption.inventory import Project, sources
from slop_guard.adoption.inventory import roots as configured_roots
from slop_guard.adoption.invocations import PYTHON, invocation, script
from slop_guard.adoption.stacks import SUITES, measured

RUNNERS = {s.command[0] for group in SUITES.values() for s in group}
NEGATED_FILTER = re.compile(r"\bnot\b")
VITEST_LITERAL_RUN = re.compile(r"[A-Za-z0-9]{2,}")
VITEST_REGEX_META = frozenset(r"\.*+?()[]{}^$")
PYTEST_SHORT_FLAGS = frozenset("qvxsl")
PYTEST_OPTIONAL_FLAGS = frozenset({"--cov"})
PYTEST_VALUE_FLAGS = frozenset(
    {"-m", "-c", "-o", "-p", "-r", "-W", "-n", "--maxfail", "--tb", "--rootdir"}
    | {"--basetemp", "--junitxml", "--ignore", "--deselect", "--timeout", "--cov-report"}
    | {"--durations", "--color", "--capture", "--import-mode", "--confcutdir"}
    | {"--cov-fail-under", "--cov-config"}
)
PYTEST_BOOL_FLAGS = frozenset(
    {"--quiet", "--verbose", "--exitfirst", "--showlocals", "--no-header", "--no-summary"}
    | {"--no-cov", "--strict-markers", "--strict-config", "--ff", "--lf", "--disable-warnings"}
    | {"--doctest-modules", "--sw", "--stepwise", "--nf", "--cache-clear"}
    | {"--runxfail", "--cov-branch"}
)
VITEST_FILTER_FLAGS = frozenset({"-t", "--testNamePattern", "--test-name-pattern"})
VITEST_VALUE_FLAGS = frozenset(
    {"-r", "--root", "-c", "--config", "--dir", "--reporter", "--bail"}
    | {"--environment", "--pool", "--project", "--outputFile"}
)
VITEST_BOOL_FLAGS = frozenset(
    {"--run", "--no-coverage", "--coverage", "--no-file-parallelism", "--isolate"}
    | {"--no-isolate", "--passWithNoTests", "--globals", "--no-color"}
)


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


def _pytest_filter(tail: list[str], index: int) -> tuple[int, bool | None] | None:
    arg = tail[index]
    if arg == "-k":
        value = tail[index + 1] if index + 1 < len(tail) else ""
        next_index = index + 2
    else:
        value = arg.removeprefix("-k=") if arg.startswith("-k=") else arg.removeprefix("-k")
        next_index = index + 1
    if not value.strip():
        return None
    return next_index, not NEGATED_FILTER.search(value)


def _standalone_pytest_option(arg: str) -> bool:
    if arg in PYTEST_BOOL_FLAGS:
        return True
    if arg.startswith("--"):
        return "=" in arg and bool(arg.partition("=")[0].removeprefix("--"))
    return bool(arg[1:]) and (arg[:2] in PYTEST_VALUE_FLAGS or set(arg[1:]) <= PYTEST_SHORT_FLAGS)


def _pytest_option(tail: list[str], index: int) -> tuple[int, bool | None] | None:
    arg = tail[index]
    if arg.startswith("-k"):
        return _pytest_filter(tail, index)
    if arg in PYTEST_OPTIONAL_FLAGS:
        step = 2 if index + 1 < len(tail) and not tail[index + 1].startswith("-") else 1
        return index + step, None
    if arg in PYTEST_VALUE_FLAGS:
        return (index + 2, None) if index + 1 < len(tail) else None
    return (index + 1, None) if _standalone_pytest_option(arg) else None


def _vitest_filter(value: str) -> bool:
    stripped = value.strip()
    if stripped[0] in {"'", '"'} and stripped[-1] == stripped[0]:
        return False
    for branch in stripped.split("|"):
        body = branch.removeprefix("^").removesuffix("$")
        if VITEST_REGEX_META & set(body) or not VITEST_LITERAL_RUN.search(body):
            return False
    return True


def _vitest_option(tail: list[str], index: int) -> tuple[int, bool | None] | None:
    arg = tail[index]
    if arg in VITEST_FILTER_FLAGS:
        value = tail[index + 1] if index + 1 < len(tail) else ""
        return (index + 2, _vitest_filter(value)) if value.strip() else None
    if "=" in arg:
        name, _, value = arg.partition("=")
        if name in VITEST_FILTER_FLAGS:
            return (index + 1, _vitest_filter(value)) if value.strip() else None
        return (index + 1, None) if name.startswith("--") and name.removeprefix("--") else None
    if arg in VITEST_VALUE_FLAGS:
        return (index + 2, None) if index + 1 < len(tail) else None
    return (index + 1, None) if arg in VITEST_BOOL_FLAGS else None


def _parse_runner_args(runner: str, tail: list[str]) -> tuple[bool, list[str]] | None:
    option_parser = {"pytest": _pytest_option, "vitest": _vitest_option}.get(runner)
    if option_parser is None:
        return None
    if runner == "vitest" and tail[:1] == ["run"]:
        tail = tail[1:]
    filtered: bool | None = None
    positionals: list[str] = []
    index = 0
    while index < len(tail):
        arg = tail[index]
        if arg == "--":
            positionals.extend(tail[index + 1 :] if runner == "pytest" else ())
            break
        if not arg.startswith("-"):
            positionals.append(arg)
            index += 1
            continue
        parsed = option_parser(tail, index)
        if parsed is None:
            return None
        index, matched = parsed
        if matched is not None:
            if runner == "vitest" and filtered is not None:
                return None
            filtered = matched
    return bool(filtered), positionals


def _normalize_path(raw: str, *, allow_nodeid: bool) -> str | None:
    path_part = raw
    if allow_nodeid and "::" in raw:
        path_part, _, nodeid = raw.partition("::")
        if not path_part or not nodeid:
            return None
    if not path_part or path_part.startswith(("/", "\\")):
        return None
    parsed = PurePosixPath(path_part)
    if ".." in parsed.parts:
        return None
    return parsed.as_posix()


def _is_narrow_target(
    raw: str, roots: set[str], test_files: set[str], *, allow_nodeid: bool
) -> bool:
    has_nodeid = allow_nodeid and "::" in raw
    norm = _normalize_path(raw, allow_nodeid=allow_nodeid)
    if norm is None or norm in roots:
        return False
    if norm in test_files:
        return True
    if has_nodeid:
        return False
    below_root = "." in roots or any(norm.startswith(root + "/") for root in roots)
    return below_root and any(path.startswith(norm + "/") for path in test_files)


def _is_valid_filtered_target(
    raw: str, roots: set[str], test_files: set[str], *, allow_nodeid: bool
) -> bool:
    norm = _normalize_path(raw, allow_nodeid=allow_nodeid)
    return norm is not None and (
        norm in roots
        or norm == "."
        or _is_narrow_target(raw, roots, test_files, allow_nodeid=allow_nodeid)
    )


def _targeted(project: Project, engine: str, args: list[str]) -> bool:
    parsed = _parse_runner_args(args[0], args[1:]) if args else None
    if parsed is None:
        return False
    filtered, positionals = parsed
    test_files = set(sources(project, engine, tests=True))
    roots = set(configured_roots(project, engine, tests=True))
    allow_nodeid = args[0] == "pytest"
    if filtered:
        return all(
            _is_valid_filtered_target(item, roots, test_files, allow_nodeid=allow_nodeid)
            for item in positionals
        )
    return bool(positionals) and all(
        _is_narrow_target(item, roots, test_files, allow_nodeid=allow_nodeid)
        for item in positionals
    )


def _positive(plan: dict, tasks: dict, settings: dict) -> tuple[dict[str, list[str]], set[str]]:
    commands = {}
    probed = set()
    probes = {probe["capability"] for probe in settings.get("probe", [])}
    for key in plan["checks"]:
        if key.startswith("challenge.") or key.endswith(".negative"):
            continue
        args = tasks.get("checks", {}).get(key)
        cap = key.removeprefix("adoption.")
        managed = args == rules.command(plan["engine"], cap)
        if managed:
            args = settings.get("checks", {}).get(cap)
        if isinstance(args, list) and all(isinstance(a, str) for a in args):
            phase = "check." + key
            commands[phase] = invocation(args)
            if managed and key.startswith("adoption.") and cap in probes:
                probed.add(phase)
    return commands, probed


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
    checks, probed = _positive(plan, tasks, settings)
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
        if (
            runner is not None
            and args[:1] == [runner]
            and "suite" in times
            and not (phase in probed and _targeted(project, engine, args))
        ):
            overlaps.append(("same test runner as full suite", ["suite", phase]))
    overlaps.extend(_reports(project, plan, tasks, checks))
    for names in groups.values():
        original = {tuple(tasks["checks"][key.removeprefix("check.")]) for key in names}
        if len(original) > 1:
            overlaps.append(("same positive command", names))
    overlaps.sort(key=lambda row: -sum(times.get(n) or 0 for n in row[1] if n != "suite"))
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
