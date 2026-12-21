"""Suggest endpoint examples from simple range guards without executing project code."""

import ast
import itertools
import re
from collections.abc import Iterator
from dataclasses import dataclass

from slop_guard.adoption.inventory import Project, file_at, sources

MAX_BYTES = 2_000_000
MAX_HINTS = 3
TS_FUNCTION = re.compile(r"^(?:export\s+)?function\s+(\w+)\s*\(\s*(\w+)\s*:\s*number\b")
TS_GUARD = re.compile(
    r"^\s*if\s*\(\s*(\w+)\s*<\s*(-?\d+)\s*\|\|\s*\1\s*>\s*(-?\d+)\s*\)"
    r"\s*\{?\s*throw\b"
)
TS_CALL = re.compile(r"\b(\w+)\(\s*(-?\d+)\s*[,)]")


@dataclass(frozen=True)
class Range:
    name: str
    argument: str
    index: int
    low: int
    high: int


def _integer(node: ast.AST) -> int | None:
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = node.operand
        if isinstance(value, ast.Constant) and type(value.value) is int:
            return -value.value
    return None


def _bounds(test: ast.expr) -> tuple[str, ast.expr, ast.expr] | None:
    match test:
        case ast.BoolOp(
            ast.Or(),
            [
                ast.Compare(ast.Name(left), [ast.Lt()], [low]),
                ast.Compare(ast.Name(right), [ast.Gt()], [high]),
            ],
        ) if left == right:
            return left, low, high
        case ast.UnaryOp(
            ast.Not(), ast.Compare(low, [ast.LtE(), ast.LtE()], [ast.Name(name), high])
        ):
            return name, low, high
    return None


def _python(tree: ast.Module) -> Iterator[Range]:
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        names = [arg.arg for arg in (*fn.args.posonlyargs, *fn.args.args)]
        for stmt in fn.body:
            if not isinstance(stmt, ast.If) or not isinstance(stmt.body[0], ast.Raise):
                continue
            bounds = _bounds(stmt.test)
            if not bounds or bounds[0] not in names:
                continue
            name, left, right = bounds
            low, high = _integer(left), _integer(right)
            if low is not None and high is not None:
                yield Range(fn.name, name, names.index(name), low, high)


def _typescript(text: str) -> Iterator[Range]:
    lines = text.splitlines()
    for signature, guard in itertools.pairwise(lines):
        fn, bounds = TS_FUNCTION.match(signature), TS_GUARD.match(guard)
        if fn and bounds and fn[2] == bounds[1]:
            yield Range(fn[1], fn[2], 0, int(bounds[2]), int(bounds[3]))


def _calls(tree: ast.Module) -> Iterator[tuple[str, int | str, int]]:
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        name = getattr(call.func, "id", None) or getattr(call.func, "attr", None)
        if not name:
            continue
        for index, arg in enumerate(call.args):
            if (value := _integer(arg)) is not None:
                yield name, index, value
        for kw in call.keywords:
            if kw.arg is not None and (value := _integer(kw.value)) is not None:
                yield name, kw.arg, value


def files(project: Project, engine: str, *, tests: bool) -> Iterator[tuple[str, str]]:
    remaining = MAX_BYTES
    for name in sources(project, engine, tests=tests):
        path = file_at(project.root, name)
        remaining -= path.stat().st_size
        if remaining < 0:
            return
        yield name, path.read_text(encoding="utf-8")


def _hints(project: Project, engine: str) -> Iterator[str]:
    ranges = []
    for path, text in files(project, engine, tests=False):
        candidates = _python(ast.parse(text)) if engine == "python" else _typescript(text)
        ranges.extend((path, item) for item in candidates if item.low < item.high)
    if not ranges:
        return
    calls = set()
    for _, text in files(project, engine, tests=True):
        if engine == "python":
            calls.update(_calls(ast.parse(text)))
        else:
            calls.update((name, 0, int(value)) for name, value in TS_CALL.findall(text))
    for path, item in ranges:
        missing = [
            str(value)
            for value in (item.low, item.high)
            if not any((item.name, arg, value) in calls for arg in (item.index, item.argument))
        ]
        if missing:
            yield (
                f"{path} · {item.name} guards {item.argument} from {item.low} to {item.high}. "
                f"Review {', '.join(missing)}. No direct literal test call "
                "seen for these endpoints. Check indirect cases first. Try moving an existing "
                "example and preserve its original assertion purpose."
            )


def advice(project: Project, engine: str) -> list[str]:
    try:
        return list(_hints(project, engine))[:MAX_HINTS]
    except (OSError, ValueError, SyntaxError, RecursionError):
        return []
