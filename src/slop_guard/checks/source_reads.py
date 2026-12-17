"""Trace source reads through path expressions and scope-local assignments."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from slop_guard.syntax import dotted_name

_READERS = frozenset({"read_text", "read_bytes", "open"})
_OPEN = frozenset({"open", "builtins.open", "io.open", "tokenize.open"})
_INSPECT = frozenset(
    {"inspect.getfile", "inspect.getsource", "inspect.getsourcefile", "inspect.getsourcelines"}
)


def _is_read(node: ast.Call, offset: int) -> bool:
    mode = next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
    if len(node.args) > offset:
        mode = node.args[offset]
    return not (
        isinstance(mode, ast.Constant)
        and isinstance(mode.value, str)
        and mode.value.startswith(("w", "a", "x"))
        and "+" not in mode.value
    )


def _receiver(call: ast.Call, called: str) -> ast.expr | None:
    if called in _OPEN:
        if not _is_read(call, 1):
            return None
        return (
            call.args[0]
            if call.args
            else next((kw.value for kw in call.keywords if kw.arg == "file"), None)
        )
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _READERS:
        return None
    if called.startswith(("pathlib.Path.", "Path.")) and call.args:
        return call.args[0]
    if call.func.attr == "open" and not _is_read(call, 0):
        return None
    return call.func.value


@dataclass(slots=True)
class SourceReads:
    roots: tuple[str, ...]
    symbols: dict[int, str]
    bindings: dict[tuple[str, str], list[ast.expr]] = field(default_factory=dict)
    callees: set[ast.expr] = field(default_factory=set)

    def collect(self, tree: ast.Module) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                self.callees.add(node.func)
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                value = node.value
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                targets = [node.target]
                value = node.iter
            else:
                continue
            for target in targets:
                if isinstance(target, ast.Name):
                    self.bindings.setdefault((self.symbols[id(node)], target.id), []).append(value)

    def _values(self, node: ast.Name) -> list[ast.expr]:
        scope = self.symbols[id(node)]
        while True:
            if (values := self.bindings.get((scope, node.id))) is not None:
                return values
            if not scope:
                return []
            scope = scope.rpartition(".")[0]

    @staticmethod
    def _parent(parts: list[str]) -> list[str]:
        if parts == ["/__file__"]:
            return []
        return ["..", *parts]

    def _components(self, node: ast.AST, seen: set[int]) -> list[str]:
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"with_name", "with_suffix", "dirname"}
        ):
            parts = self._parts(node.func.value, seen)
            return [*self._parent(parts), *(p for arg in node.args for p in self._parts(arg, seen))]
        if isinstance(node, ast.Attribute) and node.attr in {"parent", "parents"}:
            parts = self._parts(node.value, seen)
            return self._parent(parts) if node.attr == "parent" else ["..", *parts]
        return [p for child in ast.iter_child_nodes(node) for p in self._parts(child, seen)]

    def _parts(self, node: ast.AST, seen: set[int]) -> list[str]:
        if id(node) in seen:
            return []
        seen.add(id(node))
        if isinstance(node, ast.Name) and node.id == "__file__":
            return ["/__file__"]
        if isinstance(node, ast.Attribute) and node.attr == "__file__":
            return ["__file__"]
        if isinstance(node, ast.Name):
            return [p for value in self._values(node) for p in self._parts(value, seen)]
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return list(PurePosixPath(node.value.replace("\\", "/")).parts)
        return self._components(node, seen)

    def detect(self, node: ast.expr, aliases: dict[str, str]) -> str:
        if isinstance(node, ast.Attribute) and node.attr in _READERS and node not in self.callees:
            return node.attr if self._is_source(node.value) else ""
        if not isinstance(node, ast.Call):
            return ""
        called = dotted_name(node.func, aliases)
        if called in _INSPECT:
            return called
        receiver = _receiver(node, called)
        return called if receiver is not None and self._is_source(receiver) else ""

    def _is_source(self, receiver: ast.expr) -> bool:
        parts = self._parts(receiver, set())
        path = "/" + "/".join(parts) + "/"
        if "__file__" in parts or "src" in parts or any(f"/{root}/" in path for root in self.roots):
            return True
        return ("/__file__" in parts and ".." not in parts) or (
            ".." in parts and any(part.endswith((".py", ".pyi")) for part in parts)
        )
