"""Detect pytest hook registration and hidden tests through static bindings."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from slop_guard.checks.bindings import Bindings, assignment_name, assignments
from slop_guard.checks.runner import RunnerControls
from slop_guard.controls import IGNORE_CONTROLS, NAMESPACES
from slop_guard.syntax import FUNCTIONS, dotted_name

type Write = tuple[str, ast.expr | None]
_PAIR_SIZE = 2
_SETATTR_ARGUMENTS = 3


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
        and dotted_name(node.func, {}).removeprefix("builtins.") in NAMESPACES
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


def _bindings(node: ast.AST) -> Iterator[Write]:
    if isinstance(node, FUNCTIONS):
        yield node.name, None
    elif isinstance(node, (ast.Import, ast.ImportFrom)):
        for alias in node.names:
            if isinstance(node, ast.Import) and alias.asname is None:
                continue
            if alias.name == "pytest" and alias.asname == "pytest_plugin":
                continue
            yield alias.asname or alias.name, None
    elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
        for target, value in assignments(node):
            if isinstance(target, ast.Name):
                yield target.id, value
            elif assignment_name(target) == "__test__":
                yield "__test__", value


def scoped_nodes(tree: ast.Module) -> Iterator[tuple[ast.AST, bool]]:
    pending: list[tuple[ast.AST, bool]] = [(tree, True)]
    while pending:
        node, module = pending.pop()
        yield node, module
        if not isinstance(node, (*FUNCTIONS, ast.Lambda)):
            pending.extend(
                (child, module and not isinstance(node, ast.ClassDef))
                for child in ast.iter_child_nodes(node)
            )


def _unsafe_switch(value: ast.expr | None, bindings: Bindings) -> bool:
    possible = list(bindings.resolve(value)) if value is not None else []
    return not possible or not all(_truthy(item) for item in possible)


def _switches(node: ast.AST, bindings: Bindings) -> Iterator[Write]:
    if isinstance(node, ast.Call):
        yield from _injections(node, bindings)
    for target, value in assignments(node):
        if isinstance(target, ast.Subscript) and _namespace(target.value):
            for name in _strings(target.slice, bindings):
                yield name, value


def _hook_access(node: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    for child in ast.walk(node):
        if (isinstance(child, ast.arg) and child.arg == "pluginmanager") or (
            isinstance(child, ast.Attribute) and child.attr == "pluginmanager"
        ):
            yield child


def _scope_controls(
    tree: ast.Module, runner: RunnerControls, allowed: tuple[str, ...] | None, *, plugin: bool
) -> Iterator[tuple[ast.AST, str]]:
    for node, module in scoped_nodes(tree):
        for name, value in _bindings(node):
            if (
                (name == "__test__" and _unsafe_switch(value, runner.bindings))
                or (name == "pytest_plugins" and module)
                or (name in IGNORE_CONTROLS and runner.conftest and module)
                or (
                    plugin
                    and name != "pytest_plugins"
                    and (name.startswith("pytest_") or name == "load_tests")
                )
            ):
                yield node, name
        if (
            plugin
            and isinstance(node, FUNCTIONS)
            and node.name.startswith("pytest_")
            and (allowed is None or node.name in allowed)
        ):
            yield from ((child, "pluginmanager") for child in _hook_access(node))
        if not runner.conftest or (
            isinstance(node, ast.Call)
            and node.args
            and not runner.is_module(node.args[0])
            and runner.bindings.names(node.func) & {"setattr", "builtins.setattr"}
        ):
            yield from _switch_controls(node, runner.bindings, module=module)


def _switch_controls(
    node: ast.AST, bindings: Bindings, *, module: bool
) -> Iterator[tuple[ast.AST, str]]:
    for name, value in _switches(node, bindings):
        if (name == "__test__" and _unsafe_switch(value, bindings)) or (
            name == "pytest_plugins" and module
        ):
            yield node, name


def collection_controls(
    tree: ast.Module,
    bindings: Bindings,
    *,
    conftest: bool,
    plugin: bool,
    allowed: tuple[str, ...] | None = None,
) -> Iterator[tuple[ast.AST, str]]:
    """Enumerate controls before applying the owner policy so init sees every entry."""
    runner = RunnerControls(tree, bindings, conftest=conftest)
    yield from _scope_controls(tree, runner, allowed, plugin=conftest or plugin)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _empty_parameters(node, bindings):
            yield node, "empty parametrization"
        for name in sorted(set(runner.controls(node))):
            yield node, name
