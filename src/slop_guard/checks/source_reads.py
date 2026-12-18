"""Trace read targets to repository paths, local fixtures or Python source metadata."""

from __future__ import annotations

import ast
import posixpath
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from slop_guard.checks.bindings import Binding, Bindings, Key
from slop_guard.checks.path_literals import (
    PathBudget,
    literal_index,
    renamed,
    string_join,
    subscript_values,
)

_READERS = frozenset({"read_text", "read_bytes", "open"})
_OPEN = frozenset(
    {
        "open",
        "builtins.open",
        "io.open",
        "io.open_code",
        "io.FileIO",
        "codecs.open",
        "tokenize.open",
    }
)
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


def _parents(paths: set[str], index: int = 0) -> set[str]:
    return {
        str(PurePosixPath(p).parents[index])
        for p in paths
        if -len(PurePosixPath(p).parents) <= index < len(PurePosixPath(p).parents)
    }


@dataclass(slots=True)
class SourceReads:
    roots: tuple[str, ...]
    bindings: Bindings
    rel: str
    budget: PathBudget = field(default_factory=PathBudget, init=False)
    _cache: dict[Binding, tuple[set[str], bool]] = field(default_factory=dict, init=False)
    _active: set[Binding] = field(default_factory=set, init=False)
    _cycles: int = field(default=0, init=False)

    def _join(self, paths: set[str], args: list[ast.expr], seen: frozenset[Key]) -> set[str]:
        for arg in args:
            if isinstance(arg, ast.Starred) and isinstance(arg.value, (ast.List, ast.Tuple)):
                paths = self._join(paths, arg.value.elts, seen)
                continue
            pieces = self._paths(arg, seen)
            if not pieces:
                return paths - {"."}
            paths = self.budget.bounded(
                posixpath.normpath(posixpath.join(p, piece))
                for p in sorted(paths)
                for piece in sorted(pieces)
            )
        return paths

    def _call_paths(self, node: ast.Call, seen: frozenset[Key]) -> set[str]:
        names = self.bindings.names(node.func)
        if names & {"os.path.dirname", "posixpath.dirname"} and node.args:
            return _parents(self._paths(node.args[0], seen))
        if names & {"sorted", "list", "tuple", "set", "iter", "reversed"} and node.args:
            return self._paths(node.args[0], seen)
        if "importlib.resources.files" in names:
            return {"<resource>"}
        if names & _JOIN:
            return self._join({"."}, node.args, seen)
        if names & {"Path.cwd", "pathlib.Path.cwd", "os.getcwd"}:
            return {"."}
        return self._method_paths(node, seen)

    def _method_paths(self, node: ast.Call, seen: frozenset[Key]) -> set[str]:
        if not isinstance(node.func, ast.Attribute):
            return set()
        receiver = node.func.value
        method = node.func.attr
        if isinstance(receiver, ast.Constant) and isinstance(receiver.value, str) and node.args:
            if method == "join":
                return self.budget.bounded(
                    posixpath.normpath(p)
                    for p in string_join(receiver.value, node.args[0], self.bindings, self.budget)
                )
            if method == "format":
                return self._format(receiver, "{}", node.args[0], seen)
        return self._path_method(method, self._paths(receiver, seen), node.args, seen)

    def _path_method(
        self, method: str, paths: set[str], args: list[ast.expr], seen: frozenset[Key]
    ) -> set[str]:
        if method in {"with_suffix", "with_stem"}:
            return self.budget.bounded(renamed(paths, method, args))
        if method == "with_name":
            return self._join(_parents(paths), args, seen)
        if method in {"joinpath", "join", "glob", "rglob"}:
            return self._join(paths, args, seen)
        if method in {"resolve", "absolute", "iterdir", "expanduser"}:
            return paths
        return set()

    def _paths(self, node: ast.expr, seen: frozenset[Key]) -> set[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return self.budget.bounded([posixpath.normpath(node.value.replace("\\", "/"))])
        if isinstance(node, (ast.Attribute, ast.Name)):
            return self._bound_paths(node, seen)
        if isinstance(node, ast.Call):
            return self._call_paths(node, seen)
        if isinstance(node, ast.BinOp):
            return self._binary_paths(node, seen)
        if isinstance(node, ast.JoinedStr):
            return {posixpath.normpath(text) for text in self._strings(node, seen)}
        return self._expression_paths(node, seen)

    def _format(
        self, pattern: ast.expr, token: str, arg: ast.expr, seen: frozenset[Key]
    ) -> set[str]:
        if not isinstance(pattern, ast.Constant) or not isinstance(pattern.value, str):
            return set()
        before, sep, after = pattern.value.partition(token)
        if not sep or token in after:
            return set()
        return self.budget.bounded(
            posixpath.normpath(before + value + after) for value in self._strings(arg, seen)
        )

    def _strings(self, node: ast.expr, seen: frozenset[Key]) -> set[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return self.budget.bounded([node.value])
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
            result = self.budget.bounded(
                text + value for text in sorted(result) for value in sorted(values)
            )
        return result

    def _binary_paths(self, node: ast.BinOp, seen: frozenset[Key]) -> set[str]:
        if isinstance(node.op, ast.Mult):
            return self.budget.repeated(node)
        if isinstance(node.op, ast.Mod):
            return self._format(node.left, "%s", node.right, seen)
        if isinstance(node.op, ast.Div):
            return self._join(self._paths(node.left, seen), [node.right], seen)
        if isinstance(node.op, ast.Add):
            return {posixpath.normpath(text) for text in self._strings(node, seen)}
        return set()

    def _expression_paths(self, node: ast.expr, seen: frozenset[Key]) -> set[str]:
        if isinstance(node, ast.Subscript):
            return self._subscript_paths(node, seen)
        if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return self._paths(node.elt, seen)
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return self.budget.bounded(
                p for item in node.elts for p in sorted(self._paths(item, seen))
            )
        if isinstance(node, ast.IfExp):
            return self.budget.bounded(
                p for branch in (node.body, node.orelse) for p in sorted(self._paths(branch, seen))
            )
        return set()

    def _bound_paths(self, node: ast.Name | ast.Attribute, seen: frozenset[Key]) -> set[str]:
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
        binding = self.bindings.binding(node, seen)
        key, values = binding
        if key in seen or binding in self._active:
            self._cycles += 1
        if not values or binding in self._active:
            return set()
        if binding in self._cache:
            paths, truncated = self._cache[binding]
            self.budget.truncations += int(truncated)
            return paths
        before = self.budget.truncations
        cycles = self._cycles
        self._active.add(binding)
        paths = self.budget.bounded(p for v in values for p in sorted(self._paths(v, seen | {key})))
        self._active.remove(binding)
        if cycles == self._cycles and key not in seen:
            self._cache[binding] = paths, before != self.budget.truncations
        return paths

    def _subscript_paths(self, node: ast.Subscript, seen: frozenset[Key]) -> set[str]:
        index = literal_index(node.slice)
        if (
            isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents"
            and isinstance(index, int)
        ):
            return _parents(self._paths(node.value.value, seen), index)
        if isinstance(node.value, (ast.Name, ast.Attribute)):
            key, _ = self.bindings.binding(node.value)
            if key in seen:
                self._cycles += 1
                return set()
            seen = seen | {key}
        return self.budget.bounded(
            p for value in subscript_values(node, self.bindings) for p in self._paths(value, seen)
        )

    def _is_source(self, receiver: ast.expr) -> bool:
        return any(
            path in {_ORIGIN, self.rel}
            or (path.startswith("<resource>/") and path.endswith((".py", ".pyi")))
            or (
                path.endswith((".py", ".pyi"))
                and any(PurePosixPath(path).is_relative_to(r) for r in self.roots)
            )
            for path in self._paths(receiver, frozenset())
        )

    def _mapped_reader(self, call: ast.Call) -> str:
        if len(call.args) > 1:
            for name in sorted(self.bindings.names(call.args[0])):
                owner, _, method = name.rpartition(".")
                if (name in _OPEN or (owner in _PATHS and method in _READERS)) and self._is_source(
                    call.args[1]
                ):
                    return name
        return ""

    def detect(self, node: ast.expr) -> str:
        if (
            isinstance(node, ast.Attribute)
            and node.attr in _READERS
            and node not in self.bindings.callees
        ):
            return node.attr if self._is_source(node.value) else ""
        if isinstance(node, ast.Call):
            for called in sorted(self.bindings.names(node.func) or {""}):
                if called in {"map", "builtins.map"}:
                    return self._mapped_reader(node)
                if called in _INSPECT:
                    return called
                receiver = _receiver(node, called)
                if receiver is not None and self._is_source(receiver):
                    return called or ast.unparse(node.func)
        return ""
