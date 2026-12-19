"""Type/validation escape-hatch and monkey-patch checks outside canonical shim paths."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding
from slop_guard.syntax import (
    build_symbol_map,
    dotted_name,
    imported_roots,
    path_matches_prefix,
    root_name,
    short_hash,
)

GETATTR_MIN_ARGS = 2


@dataclass(frozen=True, slots=True)
class _FileEscapeContext:
    rel: str
    aliases: dict[str, str]
    imported: set[str]
    in_bootstrap: bool


def _is_setattr_escape(called: str, node: ast.Call) -> bool:
    return called in {"object.__setattr__", "builtins.object.__setattr__"} or (
        called in {"getattr", "builtins.getattr"}
        and len(node.args) >= GETATTR_MIN_ARGS
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value == "__setattr__"
    )


def _check_call_escape(ctx: _FileEscapeContext, node: ast.Call, sym: str) -> Finding | None:
    called = dotted_name(node.func, ctx.aliases)
    fp = short_hash(ast.unparse(node))
    rule_msg: tuple[str, str] | None = None
    if called in {"typing.cast", "typing_extensions.cast"}:
        rule_msg = ("no-cast-outside-shims", "`typing.cast` is banned outside shims.")
    elif _is_setattr_escape(called, node):
        rule_msg = (
            "no-object-setattr-outside-shims",
            "`object.__setattr__` is banned outside shims.",
        )
    elif isinstance(node.func, ast.Attribute) and node.func.attr == "model_construct":
        rule_msg = (
            "no-model-construct-outside-shims",
            "`model_construct()` bypasses validation and is banned outside shims.",
        )
    elif (
        called in {"setattr", "delattr", "builtins.setattr", "builtins.delattr"}
        and node.args
        and root_name(node.args[0]) in ctx.imported
    ):
        rule_msg = (
            "no-import-patch-outside-shims",
            "Mutating an imported object via setattr/delattr is banned outside shims.",
        )
    elif called in {"__import__", "builtins.__import__"} and not ctx.in_bootstrap:
        rule_msg = (
            "no-dynamic-import",
            "Dynamic `__import__` is banned outside configured bootstrap paths.",
        )
    if rule_msg is None:
        return None
    return Finding(
        rule=rule_msg[0],
        path=ctx.rel,
        line=node.lineno,
        symbol=sym,
        fingerprint=fp,
        message=rule_msg[1],
    )


def _check_mutation_targets(
    ctx: _FileEscapeContext,
    node: ast.Assign | ast.AugAssign | ast.Delete,
    sym: str,
) -> list[Finding]:
    targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
    findings: list[Finding] = []
    for target in targets:
        if isinstance(target, ast.Attribute) and root_name(target) in ctx.imported:
            findings.append(
                Finding(
                    rule="no-import-patch-outside-shims",
                    path=ctx.rel,
                    line=node.lineno,
                    symbol=sym,
                    fingerprint=short_hash(ast.unparse(target)),
                    message="Monkey-patching an imported object is banned outside shims.",
                )
            )
        elif (
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Call)
            and dotted_name(target.value.func, ctx.aliases) in {"vars", "builtins.vars"}
        ):
            findings.append(
                Finding(
                    rule="no-import-patch-outside-shims",
                    path=ctx.rel,
                    line=node.lineno,
                    symbol=sym,
                    fingerprint=short_hash(ast.unparse(target)),
                    message="Mutating via `vars(...)[...] = ...` is banned outside shims.",
                )
            )
    return findings


def _is_any(node: ast.AST, aliases: dict[str, str]) -> bool:
    return isinstance(node, (ast.Name, ast.Attribute)) and dotted_name(node, aliases) in {
        "typing.Any",
        "typing_extensions.Any",
    }


def _annotation(node: ast.AST) -> ast.expr | None:
    if isinstance(node, (ast.AnnAssign, ast.arg)):
        return node.annotation
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return node.returns
    if isinstance(node, ast.TypeAlias):
        return node.value
    return None


def _type_children(expr: ast.AST, aliases: dict[str, str]) -> list[ast.AST]:
    if isinstance(expr, ast.Subscript):
        name = dotted_name(expr.value, aliases)
        if name in {"typing.Literal", "typing_extensions.Literal"}:
            return []
        if name in {"typing.Annotated", "typing_extensions.Annotated"}:
            return (
                [expr.slice.elts[0]]
                if isinstance(expr.slice, ast.Tuple) and expr.slice.elts
                else []
            )
    if isinstance(expr, ast.Call):
        return []
    return list(ast.iter_child_nodes(expr))


def _quoted_any(annotation: ast.expr, aliases: dict[str, str]) -> list[int]:
    """Inspect forward references as syntax, excluding literal values and annotation metadata."""
    pending: list[tuple[ast.AST, int | None]] = [(annotation, None)]
    lines: list[int] = []
    while pending:
        expr, origin = pending.pop()
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            try:
                quoted = ast.parse(expr.value.strip(), mode="eval").body
            except (SyntaxError, ValueError, RecursionError):
                continue
            pending.append((quoted, origin or expr.lineno))
        elif origin is not None and _is_any(expr, aliases):
            lines.append(origin)
        else:
            pending.extend((child, origin) for child in _type_children(expr, aliases))
    return lines


def _any_finding(ctx: _FileEscapeContext, line: int, sym: str) -> Finding:
    return Finding(
        rule="no-any-outside-shims",
        path=ctx.rel,
        line=line,
        symbol=sym,
        fingerprint="typing.Any",
        message="`typing.Any` is banned outside canonical shim paths.",
    )


def _check_node_escape(ctx: _FileEscapeContext, node: ast.AST, sym: str) -> list[Finding]:
    if isinstance(node, (ast.Name, ast.Attribute)) and _is_any(node, ctx.aliases):
        return [_any_finding(ctx, node.lineno, sym)]
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return [
            Finding(
                rule="no-dunder-dict-outside-shims",
                path=ctx.rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=short_hash(ast.unparse(node)),
                message="Direct `.__dict__` access is banned outside canonical shim paths.",
            )
        ]
    if isinstance(node, ast.Attribute) and dotted_name(node, ctx.aliases) in {
        "object.__setattr__",
        "builtins.object.__setattr__",
    }:
        return [
            Finding(
                rule="no-object-setattr-outside-shims",
                path=ctx.rel,
                line=node.lineno,
                symbol=sym,
                fingerprint="object.__setattr__",
                message="Referencing `object.__setattr__` is banned outside shim paths.",
            )
        ]
    if isinstance(node, ast.Call):
        found = _check_call_escape(ctx, node, sym)
        return [] if found is None else [found]
    if isinstance(node, (ast.Assign, ast.AugAssign, ast.Delete)):
        return _check_mutation_targets(ctx, node, sym)
    return []


def check_escapes_and_monkey_patches(
    rel: str,
    tree: ast.Module,
    aliases: dict[str, str],
    config: SlopGuardConfig,
) -> list[Finding]:
    """Reject type/immutability escapes and runtime monkey-patches outside shims."""
    if path_matches_prefix(rel, config.shim_paths) and Path(rel).name not in {
        "__init__.py",
        "__init__.pyi",
    }:
        return []

    ctx = _FileEscapeContext(
        rel=rel,
        aliases=aliases,
        imported=imported_roots(tree),
        in_bootstrap=path_matches_prefix(rel, config.bootstrap_paths),
    )
    sym_map = build_symbol_map(tree)
    findings: list[Finding] = []
    for node in ast.walk(tree):
        sym = sym_map.get(id(node), "")
        findings.extend(_check_node_escape(ctx, node, sym))
        if (annotation := _annotation(node)) is not None:
            findings.extend(
                _any_finding(ctx, line, sym) for line in _quoted_any(annotation, aliases)
            )
    return findings
