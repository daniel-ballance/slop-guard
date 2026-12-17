"""Shared pure AST analysis helpers used across slop-guard check modules."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
NESTING_BLOCKS = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.TryStar,
    ast.Match,
)


def short_hash(text: str) -> str:
    """Return a compact stable SHA-256 fingerprint."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def path_matches_prefix(rel_path: str, prefixes: tuple[str, ...]) -> bool:
    """Return True if rel_path equals or lives inside any configured POSIX prefix."""
    clean = rel_path.strip("/")
    return any(clean == prefix or clean.startswith(f"{prefix}/") for prefix in prefixes if prefix)


def dotted_name(expr: ast.AST, aliases: dict[str, str]) -> str:
    """Resolve an AST Name or Attribute chain through import aliases."""
    if isinstance(expr, ast.Name):
        return aliases.get(expr.id, expr.id)
    if isinstance(expr, ast.Attribute):
        prefix = dotted_name(expr.value, aliases)
        return f"{prefix}.{expr.attr}" if prefix else expr.attr
    return ""


def root_name(expr: ast.AST) -> str | None:
    """Return the leftmost identifier name of an Attribute chain."""
    cur = expr
    while isinstance(cur, ast.Attribute):
        cur = cur.value
    return cur.id if isinstance(cur, ast.Name) else None


def build_aliases(tree: ast.AST) -> dict[str, str]:
    """Map local bound names to their full imported module or symbol paths."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                aliases[bound] = alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                bound = alias.asname or alias.name
                aliases[bound] = f"{mod}.{alias.name}" if mod else alias.name
    return aliases


def imported_roots(tree: ast.Module) -> set[str]:
    """Collect local identifier roots introduced by import statements."""
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                roots.add(alias.asname or alias.name)
    return roots


def docstring_expr_ids(tree: ast.AST) -> set[int]:
    """Return object IDs of legitimate module/class/function docstring Expr nodes."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            ids.add(id(node.body[0]))
    return ids


def nesting_depth(node: ast.AST, depth: int = 0) -> int:
    """Compute maximum control-flow nesting depth inside a function (flat elif unpenalized)."""
    best = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (*FUNCTIONS, ast.ClassDef)):
            continue
        is_elif = (
            isinstance(node, ast.If)
            and isinstance(child, ast.If)
            and child in node.orelse
            and child.col_offset == node.col_offset
        )
        inc = 1 if (isinstance(child, NESTING_BLOCKS) and not is_elif) else 0
        best = max(best, nesting_depth(child, depth + inc))
    return best


def build_symbol_map(tree: ast.Module) -> dict[int, str]:
    """Map AST node object IDs to their enclosing qualified class/function name."""
    mapping: dict[int, str] = {}

    def _visit(node: ast.AST, stack: list[str]) -> None:
        current = ".".join(stack)
        mapping[id(node)] = current
        if isinstance(node, (ast.ClassDef, *FUNCTIONS)):
            next_stack = [*stack, node.name]
            mapping[id(node)] = ".".join(next_stack)
            for child in ast.iter_child_nodes(node):
                _visit(child, next_stack)
        else:
            for child in ast.iter_child_nodes(node):
                _visit(child, stack)

    _visit(tree, [])
    return mapping


def symbol_at_line(tree: ast.Module, line: int) -> str:
    """Return the innermost enclosing class/function name covering `line`."""
    best = ""
    best_span = 10**9
    sym_map = build_symbol_map(tree)
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.ClassDef, *FUNCTIONS))
            and node.end_lineno is not None
            and node.lineno <= line <= node.end_lineno
        ):
            span = node.end_lineno - node.lineno
            if span < best_span:
                best_span = span
                best = sym_map.get(id(node), node.name)
    return best


def package_root_name(rel_path: str, source_roots: tuple[str, ...]) -> str:
    """Extract top-level Python package name for a source file relative path."""
    parts = Path(rel_path).parts
    if not parts:
        return ""
    for src_root in source_roots:
        root_parts = Path(src_root).parts
        if parts[: len(root_parts)] == root_parts:
            if len(parts) > len(root_parts):
                return parts[len(root_parts)]
            return root_parts[-1]
    return parts[0]
