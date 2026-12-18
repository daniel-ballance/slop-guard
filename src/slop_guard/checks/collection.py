"""Detect pytest hook registration and hidden tests through static bindings."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from slop_guard.checks.bindings import Bindings, assignment_name, assignments
from slop_guard.syntax import dotted_name

type Write = tuple[str, ast.expr | None]
_CONTROLS = {"collect_ignore", "collect_ignore_glob", "load_tests"}
_PAIR_SIZE = 2
_SETATTR_ARGUMENTS = 3
_NAMESPACES = {"globals", "locals", "vars"}


def _truthy(value: ast.expr) -> bool:
    if isinstance(value, ast.Constant):
        return bool(value.value)
    if isinstance(value, (ast.Tuple, ast.List, ast.Set)):
        return any(not isinstance(elt, ast.Starred) for elt in value.elts)
    if isinstance(value, ast.Dict):
        return any(key is not None for key in value.keys)
    return False


def _empty(value: ast.expr) -> bool:
    if isinstance(value, (ast.Tuple, ast.List, ast.Set)):
        return not value.elts
    if isinstance(value, ast.Dict):
        return not value.keys
    if isinstance(value, ast.Constant):
        return value.value in ("", b"")
    if not isinstance(value, ast.Call) or value.keywords:
        return False
    name = dotted_name(value.func, {}).removeprefix("builtins.")
    if name in {"list", "tuple", "dict", "set", "frozenset", "str"}:
        return not value.args
    return (
        name == "range"
        and len(value.args) == 1
        and isinstance(value.args[0], ast.Constant)
        and value.args[0].value == 0
    )


def _empty_parameters(node: ast.Call, bindings: Bindings) -> bool:
    if not (
        bindings.names(node.func) & {"pytest.mark.parametrize", "_pytest.mark.MARK_GEN.parametrize"}
    ):
        return False
    values = (
        node.args[1]
        if len(node.args) > 1
        else next((kw.value for kw in node.keywords if kw.arg == "argvalues"), None)
    )
    return values is not None and any(_empty(item) for item in bindings.resolve(values))


def _strings(node: ast.expr, bindings: Bindings) -> Iterator[str]:
    for key in bindings.resolve(node):
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            yield key.value


def _pairs(item: ast.expr) -> Iterator[tuple[ast.expr | None, ast.expr]]:
    if isinstance(item, ast.Dict):
        yield from zip(item.keys, item.values, strict=True)
    elif isinstance(item, (ast.Tuple, ast.List)):
        for pair in item.elts:
            if isinstance(pair, (ast.Tuple, ast.List)) and len(pair.elts) == _PAIR_SIZE:
                yield pair.elts[0], pair.elts[1]


def _mapping(node: ast.expr, bindings: Bindings) -> Iterator[Write]:
    for item in bindings.resolve(node):
        if isinstance(item, ast.Call) and dotted_name(item.func, {}) == "dict":
            yield from ((kw.arg, kw.value) for kw in item.keywords if kw.arg is not None)
        for key, value in _pairs(item):
            if key is not None:
                yield from ((name, value) for name in _strings(key, bindings))


def _namespace(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and dotted_name(node.func, {}).removeprefix("builtins.") in _NAMESPACES
    )


def _injections(node: ast.Call, bindings: Bindings) -> Iterator[Write]:
    if (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "update"
        and _namespace(node.func.value)
    ):
        for mapping in node.args:
            yield from _mapping(mapping, bindings)
        for kw in node.keywords:
            if kw.arg is None:
                yield from _mapping(kw.value, bindings)
            else:
                yield kw.arg, kw.value
    elif len(node.args) >= _SETATTR_ARGUMENTS and bindings.names(node.func) & {
        "setattr",
        "builtins.setattr",
    }:
        for key in _strings(node.args[1], bindings):
            yield key, node.args[2]


def _writes(node: ast.AST, bindings: Bindings) -> Iterator[Write]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        yield node.name, None
    elif isinstance(node, ast.TypeAlias):
        yield node.name.id, None
    elif isinstance(node, ast.MatchMapping) and node.rest is not None:
        yield node.rest, None
    elif isinstance(node, (ast.Import, ast.ImportFrom)):
        for alias in node.names:
            yield alias.asname or alias.name.partition(".")[0], None
    elif isinstance(node, ast.Call):
        yield from _injections(node, bindings)
    elif (
        isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name is not None
    ):
        yield node.name, None
    yield from _assigned_names(node, bindings)


def _assigned_names(node: ast.AST, bindings: Bindings) -> Iterator[Write]:
    for target, assigned in assignments(node):
        value = assigned if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) else None
        if isinstance(target, ast.Subscript) and _namespace(target.value):
            for key in _strings(target.slice, bindings):
                yield key, value
        else:
            yield assignment_name(target), value


def collection_control(node: ast.AST, bindings: Bindings, allowed: tuple[str, ...]) -> str:
    """Return the forbidden control, if any, introduced by this statement."""
    if isinstance(node, ast.Call) and _empty_parameters(node, bindings):
        return "empty parametrization"
    for name, value in _writes(node, bindings):
        if name in _CONTROLS or (name.startswith("pytest_") and name not in allowed):
            return name
        if name == "__test__":
            possible = list(bindings.resolve(value)) if value is not None else []
            if not possible or not all(_truthy(item) for item in possible):
                return name
    return ""
