"""Pure literal operations for static test read targets."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from pathlib import PurePosixPath

from slop_guard.checks.bindings import Bindings

_MAX_CANDIDATES = 64
_MAX_LENGTH = 4096


class UnresolvedPathError(Exception):
    """One expression exceeded the static resolution budget."""


def bounded(candidates: Iterable[str]) -> set[str]:
    result: set[str] = set()
    for candidate in candidates:
        result.add(candidate)
        if len(result) > _MAX_CANDIDATES or len(candidate) > _MAX_LENGTH:
            raise UnresolvedPathError
    return result


def literal_index(node: ast.expr) -> int | str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int)):
        return node.value
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, int)
    ):
        return -node.operand.value
    return None


def subscript_values(node: ast.Subscript, bindings: Bindings) -> Iterator[ast.expr]:
    index = literal_index(node.slice)
    if index is None:
        return
    for value in bindings.resolve(node.value):
        if isinstance(value, ast.Dict):
            for key, item in zip(value.keys, value.values, strict=True):
                if key is not None and literal_index(key) == index:
                    yield item
        elif (
            isinstance(index, int)
            and isinstance(value, (ast.List, ast.Tuple))
            and -len(value.elts) <= index < len(value.elts)
        ):
            yield value.elts[index]


def renamed(paths: set[str], method: str, args: list[ast.expr]) -> set[str]:
    if not args or not isinstance(args[0], ast.Constant) or not isinstance(args[0].value, str):
        return paths
    name = args[0].value
    result = set()
    for path in paths:
        p = PurePosixPath(path)
        try:
            result.add(str(p.with_suffix(name) if method == "with_suffix" else p.with_stem(name)))
        except ValueError:
            continue
    return result


def string_join(separator: str, items: ast.expr, bindings: Bindings) -> Iterator[str]:
    for seq in bindings.resolve(items):
        if isinstance(seq, (ast.Tuple, ast.List)):
            parts = [
                part.value
                for part in seq.elts
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            ]
            if len(parts) == len(seq.elts):
                if len(separator) * max(len(parts) - 1, 0) > _MAX_LENGTH:
                    raise UnresolvedPathError
                yield separator.join(parts)
