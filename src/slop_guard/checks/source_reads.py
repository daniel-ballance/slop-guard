"""Trace read targets to repository paths, local fixtures or Python source metadata."""

from __future__ import annotations

import ast
import posixpath
from dataclasses import dataclass
from pathlib import PurePosixPath

from slop_guard.checks.bindings import Bindings

_READERS = frozenset({"read_text", "read_bytes", "open"})
_OPEN = frozenset({"open", "builtins.open", "io.open", "io.FileIO", "codecs.open", "tokenize.open"})
_INSPECT = frozenset(
    {
        "inspect.getfile",
        "inspect.getsource",
        "inspect.getsourcefile",
        "inspect.getsourcelines",
        "inspect.findsource",
    }
)
_PATHS = frozenset(
    prefix + cls
    for prefix in ("", "pathlib.")
    for cls in ("Path", "PosixPath", "WindowsPath", "PurePath", "PurePosixPath")
)
_JOIN = _PATHS | {
    "os.path.join",
    "glob.glob",
    "glob.iglob",
    "posixpath.join",
    "str",
    "os.fspath",
    "os.path.abspath",
    "os.path.realpath",
    "os.path.normpath",
    "contextlib.nullcontext",
    "nullcontext",
}
_ORIGIN = "<module-source>"


def _arg(call: ast.Call, offset: int, *keys: str) -> ast.expr | None:
    if len(call.args) > offset:
        return call.args[offset]
    return next((kw.value for kw in call.keywords if kw.arg in keys), None)


def _is_read(node: ast.Call, offset: int) -> bool:
    mode = _arg(node, offset, "mode")
    return not (
        isinstance(mode, ast.Constant)
        and isinstance(mode.value, str)
        and mode.value.startswith(("w", "a", "x"))
        and "+" not in mode.value
    )


def _receiver(call: ast.Call, called: str) -> ast.expr | None:
    if called in _OPEN:
        return _arg(call, 0, "file", "filename", "name") if _is_read(call, 1) else None
    if called.startswith("linecache."):
        return _arg(call, 0, "filename")
    owner, _, method = called.rpartition(".")
    if method in _READERS and owner in _PATHS:
        return _arg(call, 0, "self") if method != "open" or _is_read(call, 1) else None
    if isinstance(call.func, ast.Attribute) and call.func.attr in _READERS:
        if call.func.attr == "open" and not _is_read(call, 0):
            return None
        return call.func.value
    return None


def _parents(paths: set[str], levels: int = 1) -> set[str]:
    return {
        str(PurePosixPath(p).parents[levels - 1])
        for p in paths
        if 0 < levels <= len(PurePosixPath(p).parents)
    }


@dataclass(slots=True)
class SourceReads:
    roots: tuple[str, ...]
    bindings: Bindings
    rel: str

    def _join(self, paths: set[str], args: list[ast.expr], seen: frozenset[int]) -> set[str]:
        for arg in args:
            pieces = self._paths(arg, seen)
            if not pieces:
                return paths - {"."}
            paths = {
                posixpath.normpath(posixpath.join(p, piece)) for p in paths for piece in pieces
            }
        return paths

    def _call_paths(self, node: ast.Call, seen: frozenset[int]) -> set[str]:
        names = self.bindings.names(node.func)
        if names & {"os.path.dirname", "posixpath.dirname"} and node.args:
            return _parents(self._paths(node.args[0], seen))
        if names & {"sorted", "list", "tuple", "set", "iter", "reversed"} and node.args:
            return self._paths(node.args[0], seen)
        if names & _JOIN:
            return self._join({"."}, node.args, seen)
        if names & {"Path.cwd", "pathlib.Path.cwd", "os.getcwd"}:
            return {"."}
        return self._method_paths(node, seen)

    def _method_paths(self, node: ast.Call, seen: frozenset[int]) -> set[str]:
        if not isinstance(node.func, ast.Attribute):
            return set()
        paths = self._paths(node.func.value, seen)
        method = node.func.attr
        if method == "with_name":
            return self._join(_parents(paths), node.args, seen)
        if method in {"joinpath", "join", "glob", "rglob"}:
            return self._join(paths, node.args, seen)
        if method in {"resolve", "absolute", "iterdir", "with_suffix"}:
            return paths
        return set()

    def _paths(self, node: ast.expr, seen: frozenset[int]) -> set[str]:
        if id(node) in seen:
            return set()
        seen = seen | {id(node)}
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {posixpath.normpath(node.value.replace("\\", "/"))}
        if isinstance(node, (ast.Attribute, ast.Name)):
            return self._bound_paths(node, seen)
        if isinstance(node, ast.Call):
            return self._call_paths(node, seen)
        if isinstance(node, ast.JoinedStr) or (
            isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)
        ):
            return {posixpath.normpath(text) for text in self._strings(node, seen)}
        return self._expression_paths(node, seen)

    def _strings(self, node: ast.expr, seen: frozenset[int]) -> set[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.FormattedValue):
            return self._paths(node.value, seen)
        if isinstance(node, ast.JoinedStr):
            parts = node.values
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            parts = [node.left, node.right]
        else:
            return self._paths(node, seen)
        result = {""}
        for part in parts:
            values = self._strings(part, seen)
            if not values:
                return {text for text in result if text.endswith("/")}
            result = {text + value for text in result for value in values}
        return result

    def _expression_paths(self, node: ast.expr, seen: frozenset[int]) -> set[str]:
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return self._join(self._paths(node.left, seen), [node.right], seen)
        if isinstance(node, ast.Subscript):
            return self._subscript_paths(node, seen)
        if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return self._paths(node.elt, seen)
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return {p for item in node.elts for p in self._paths(item, seen)}
        if isinstance(node, ast.IfExp):
            return self._paths(node.body, seen) | self._paths(node.orelse, seen)
        return set()

    def _bound_paths(self, node: ast.Name | ast.Attribute, seen: frozenset[int]) -> set[str]:
        if isinstance(node, ast.Name) and node.id == "__file__":
            return {self.rel}
        if isinstance(node, ast.Attribute):
            if node.attr == "parent":
                return _parents(self._paths(node.value, seen))
            if node.attr == "__file__" or (
                isinstance(node.value, ast.Attribute)
                and (node.value.attr, node.attr)
                in {("__spec__", "origin"), ("__code__", "co_filename")}
            ):
                return {_ORIGIN}
        return {p for value in self.bindings.values(node) for p in self._paths(value, seen)}

    def _subscript_paths(self, node: ast.Subscript, seen: frozenset[int]) -> set[str]:
        if (
            isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
        ):
            return _parents(self._paths(node.value.value, seen), node.slice.value + 1)
        return set()

    def _is_source(self, receiver: ast.expr) -> bool:
        return any(
            path in {_ORIGIN, self.rel}
            or any(PurePosixPath(path).is_relative_to(r) for r in self.roots)
            for path in self._paths(receiver, frozenset())
        )

    def detect(self, node: ast.expr) -> str:
        if (
            isinstance(node, ast.Attribute)
            and node.attr in _READERS
            and node not in self.bindings.callees
        ):
            return node.attr if self._is_source(node.value) else ""
        if isinstance(node, ast.Call):
            for called in sorted(self.bindings.names(node.func) or {""}):
                if called in _INSPECT:
                    return called
                receiver = _receiver(node, called)
                if receiver is not None and self._is_source(receiver):
                    return called or ast.unparse(node.func)
        return ""
