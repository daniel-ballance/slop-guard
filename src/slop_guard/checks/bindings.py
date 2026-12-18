"""Resolve local names and assignment targets for test-integrity checks."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from slop_guard.syntax import build_aliases, build_symbol_map, dotted_name

type Key = tuple[str, str]
type Binding = tuple[Key, tuple[ast.expr, ...]]


def _unpack(target: ast.expr, value: ast.expr | None) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    if isinstance(target, ast.Starred):
        yield from _unpack(target.value, value)
    elif isinstance(target, (ast.List, ast.Tuple)):
        if isinstance(value, (ast.List, ast.Tuple)) and len(target.elts) == len(value.elts):
            for part, item in zip(target.elts, value.elts, strict=True):
                yield from _unpack(part, item)
        else:
            for part in target.elts:
                yield from _unpack(part, value)
    else:
        yield target, value


def _loop(target: ast.expr, items: ast.expr) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    if (
        isinstance(items, ast.Call)
        and dotted_name(items.func, {}) in {"enumerate", "builtins.enumerate"}
        and items.args
        and isinstance(target, (ast.Tuple, ast.List))
        and len(target.elts) > 1
    ):
        yield from _unpack(target.elts[0], None)
        yield from _loop(target.elts[1], items.args[0])
    elif isinstance(items, (ast.List, ast.Tuple, ast.Set)):
        for item in items.elts:
            yield from _unpack(target, item)
    else:
        yield from _unpack(target, items)


def assignments(node: ast.AST) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    """Pair assignment targets with known values, including destructuring."""
    if isinstance(node, ast.Assign):
        for target in node.targets:
            yield from _unpack(target, node.value)
    elif isinstance(node, (ast.AnnAssign, ast.NamedExpr, ast.AugAssign)):
        yield from _unpack(node.target, node.value)
    elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
        yield from _loop(node.target, node.iter)
    elif isinstance(node, ast.withitem) and node.optional_vars is not None:
        yield from _unpack(node.optional_vars, node.context_expr)


def assignment_name(target: ast.expr) -> str:
    """Identify assignment targets on names and attributes."""
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return ""


class Bindings:
    """Index possible values without mixing unrelated tests or following cycles."""

    def __init__(self, tree: ast.Module) -> None:
        self.symbols = build_symbol_map(tree)
        self.aliases = build_aliases(tree)
        self.callees: set[ast.expr] = set()
        self._cycles = 0
        self._names: dict[Binding, set[str]] = {}
        self._bindings: dict[tuple[str, str], list[ast.expr]] = {}
        self._redirects: dict[tuple[str, str], str] = {}
        self._direct = {
            stmt
            for scope in ast.walk(tree)
            if isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            for stmt in scope.body
            if isinstance(stmt, (ast.Assign, ast.AnnAssign))
        }
        self._writes: dict[ast.expr, ast.AST] = {}
        self._collect_declarations(tree)
        for node in ast.walk(tree):
            for target, value in assignments(node):
                if isinstance(target, (ast.Name, ast.Attribute)) and value is not None:
                    self._bindings.setdefault(self._key(target), []).append(value)
                    self._writes[value] = node

    def _collect_declarations(self, tree: ast.Module) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                self.callees.add(node.func)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname is None:
                        top = alias.name.split(".", 1)[0]
                        self.aliases[top] = top
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                scope = self.symbols[id(node)]
                outer = "" if isinstance(node, ast.Global) else scope.rpartition(".")[0]
                for name in node.names:
                    self._redirects[scope, name] = outer

    def _key(self, node: ast.expr) -> tuple[str, str]:
        name = dotted_name(node, {})
        scope = self.symbols[id(node)]
        if name.startswith("self."):
            scope = scope.rpartition(".")[0]
        return self._redirects.get((scope, name), scope), name

    def binding(self, node: ast.expr, seen: frozenset[Key] = frozenset()) -> Binding:
        """Re-entry may only follow an earlier unconditional write in the same scope."""
        scope, name = self._key(node)
        while True:
            if (values := self._bindings.get((scope, name))) is not None:
                if scope == self.symbols[id(node)]:
                    values = self._reaching_values(scope, node, values)
                if (scope, name) in seen:
                    values = [
                        v
                        for v in values
                        if self._writes[v] in self._direct
                        and scope == self.symbols[id(node)] == self.symbols[id(v)]
                    ]
                return (scope, name), tuple(values)
            if not scope:
                return (scope, name), ()
            scope = scope.rpartition(".")[0]

    def resolve(self, node: ast.expr) -> Iterator[ast.expr]:
        """Follow simple aliases without reevaluating shared bindings."""
        pending = [node]
        seen: set[Binding] = set()
        while pending:
            item = pending.pop()
            if isinstance(item, (ast.Name, ast.Attribute)):
                binding = self.binding(item)
                if binding in seen:
                    continue
                seen.add(binding)
                if binding[1]:
                    pending.extend(binding[1])
                    continue
            yield item

    def _reaching_values(
        self, scope: str, node: ast.expr, values: list[ast.expr]
    ) -> list[ast.expr]:
        """Keep only the latest unconditional local assignment before this use."""
        possible = []
        latest = None
        for value in values:
            stmt = self._writes[value]
            if stmt not in self._direct or self.symbols[id(stmt)] != scope:
                possible.append(value)
                continue
            end = (value.end_lineno or value.lineno, value.end_col_offset or value.col_offset)
            if end > (node.lineno, node.col_offset):
                continue
            if latest is None or (value.lineno, value.col_offset) > (
                latest.lineno,
                latest.col_offset,
            ):
                latest = value
        if latest is not None:
            possible.insert(0, latest)
        return possible

    def names(self, node: ast.expr, seen: frozenset[Key] = frozenset()) -> set[str]:
        if isinstance(node, ast.Name):
            names = {dotted_name(node, self.aliases)}
            binding = self.binding(node)
            key, values = binding
            if key in seen:
                self._cycles += 1
            if key in seen or not values:
                return names
            if binding in self._names:
                return self._names[binding]
            before = self._cycles
            for value in values:
                names.update(self.names(value, seen | {key}))
            if before == self._cycles:
                self._names[binding] = names
            return names
        if isinstance(node, ast.Attribute):
            return {f"{p}.{node.attr}" for p in self.names(node.value, seen)}
        if (
            isinstance(node, ast.Call)
            and dotted_name(node.func, self.aliases) in {"getattr", "builtins.getattr"}
            and len(node.args) > 1
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            return {f"{p}.{node.args[1].value}" for p in self.names(node.args[0], seen)}
        return set()
