"""Recognize writes to pytest's execution objects and module namespaces."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from slop_guard.checks.bindings import Bindings, assignments
from slop_guard.controls import (
    DYNAMIC_CALLS,
    ITEM_ATTRIBUTES,
    ITEM_PARAMETERS,
    MUTATORS,
    NAMESPACES,
    plugin_method,
)
from slop_guard.syntax import FUNCTIONS


def _modules(tree: ast.Module) -> set[str]:
    return {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }


class RunnerControls:
    def __init__(self, tree: ast.Module, bindings: Bindings, *, conftest: bool) -> None:
        self.bindings = bindings
        self.conftest = conftest
        self.modules = _modules(tree) if conftest else set()
        self.params: dict[str, set[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, FUNCTIONS):
                params = {
                    arg.arg
                    for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
                }
                names = params & ITEM_PARAMETERS
                if "request" in params and any(
                    self.bindings.names(d.func if isinstance(d, ast.Call) else d)
                    & {"pytest.fixture", "fixture"}
                    for d in node.decorator_list
                ):
                    names.add("request")
                self.params[bindings.symbols[id(node)]] = names

    def is_module(self, node: ast.expr) -> bool:
        if self.bindings.names(node) & self.modules:
            return True
        return any(
            isinstance(value, ast.Subscript) and "sys.modules" in self.bindings.names(value.value)
            for value in self.bindings.resolve(node)
        )

    def _namespaces(self, node: ast.expr) -> Iterator[str]:
        if "sys.modules" in self.bindings.names(node):
            yield "sys.modules"
        for value in self.bindings.resolve(node):
            if isinstance(value, ast.Call):
                for name in self.bindings.names(value.func):
                    if (simple := name.removeprefix("builtins.")) in NAMESPACES:
                        yield simple
            if (
                isinstance(value, ast.Attribute)
                and value.attr == "__dict__"
                and self.is_module(value.value)
            ):
                yield "module.__dict__"
            if isinstance(value, ast.Subscript) and "sys.modules" in self.bindings.names(
                value.value
            ):
                yield "sys.modules"

    def _namespace_call(self, call: ast.Call) -> Iterator[str]:
        for name in self.bindings.names(call.func):
            simple = name.removeprefix("builtins.")
            if simple in DYNAMIC_CALLS:
                yield f"builtins.{simple}"
            elif (
                simple in {"setattr", "object.__setattr__"}
                and call.args
                and self.is_module(call.args[0])
            ):
                yield "builtins.setattr" if simple == "setattr" else simple
        for func in self.bindings.resolve(call.func):
            if isinstance(func, ast.Attribute) and func.attr in MUTATORS:
                for namespace in self._namespaces(func.value):
                    yield f"{namespace}.{func.attr}"

    def _writes(self, node: ast.AST, target: ast.expr) -> Iterator[str]:
        if (
            isinstance(node, ast.AugAssign)
            and isinstance(node.op, ast.BitOr)
            and (destinations := set(self._namespaces(target)))
        ):
            yield from (f"{namespace}.ior" for namespace in destinations)
            return
        if isinstance(target, (ast.Subscript, ast.Attribute)):
            for namespace in self._namespaces(target.value):
                yield f"{namespace}.write"
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "__dict__"
                and self.is_module(target.value)
            ):
                yield "module.__dict__.write"

    def _origins(self, receiver: ast.expr) -> Iterator[str]:
        pending = [receiver]
        seen: set[ast.expr] = set()
        while pending:
            node = pending.pop()
            if node in seen:
                continue
            seen.add(node)
            for value in self.bindings.resolve(node):
                if isinstance(value, ast.Name):
                    yield value.id
                elif isinstance(value, (ast.Attribute, ast.Subscript)):
                    pending.append(value.value)
                elif isinstance(value, ast.Call):
                    pending.append(value.func)

    def _item(self, target: ast.Attribute) -> Iterator[str]:
        scope = self.bindings.symbols[id(target)]
        origins = set(self._origins(target.value))
        while scope:
            for param in origins.intersection(self.params.get(scope, ())):
                yield f"{param}.{target.attr}"
            scope = scope.rpartition(".")[0]

    def _plugin_calls(self, node: ast.Call) -> Iterator[str]:
        for func in self.bindings.resolve(node.func):
            if not isinstance(func, ast.Attribute):
                continue
            name = f"pluginmanager.{func.attr}"
            if not plugin_method(name):
                continue
            if any(
                n.split(".")[-1] == "pluginmanager" for n in self.bindings.names(func.value)
            ) or any(
                isinstance(owner, ast.Attribute) and owner.attr == "pluginmanager"
                for owner in self.bindings.resolve(func.value)
            ):
                yield name

    def controls(self, node: ast.AST) -> Iterator[str]:
        if isinstance(node, ast.Call):
            yield from self._plugin_calls(node)
            if self.conftest:
                yield from self._namespace_call(node)
        if (
            self.conftest
            and isinstance(node, ast.ImportFrom)
            and any(a.name == "*" for a in node.names)
        ):
            yield "import.star"
        for target, _ in assignments(node):
            if self.conftest:
                yield from self._writes(node, target)
            if isinstance(target, ast.Attribute) and target.attr in ITEM_ATTRIBUTES:
                yield from self._item(target)
