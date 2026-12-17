"""Inline `#` comment ban and bare non-docstring string comment checks."""

from __future__ import annotations

import ast
import io
import tokenize

from slop_guard.findings import Finding
from slop_guard.syntax import build_symbol_map, docstring_expr_ids, short_hash, symbol_at_line


def check_comments(rel: str, text: str, tree: ast.Module | None) -> list[Finding]:
    """Reject inline `#` comments in source files."""
    findings: list[Finding] = []
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type == tokenize.COMMENT:
            line = tok.start[0]
            sym = symbol_at_line(tree, line) if tree is not None else ""
            findings.append(
                Finding(
                    rule="no-hash-comments",
                    path=rel,
                    line=line,
                    symbol=sym,
                    fingerprint=short_hash(tok.string.strip()),
                    message=(
                        f"Inline '#' comment {tok.string!r} is banned in source files. "
                        "Fix the root cause, use docstrings/types for public intent, or "
                        "quarantine upstream workarounds in configured shim paths."
                    ),
                )
            )
    return findings


def check_bare_strings(rel: str, tree: ast.Module) -> list[Finding]:
    """Reject non-docstring bare string expression statements."""
    doc_ids = docstring_expr_ids(tree)
    sym_map = build_symbol_map(tree)
    return [
        Finding(
            rule="no-bare-string-comment",
            path=rel,
            line=node.lineno,
            symbol=sym_map.get(id(node), ""),
            fingerprint=short_hash(node.value.value.strip()),
            message=(
                "Bare non-docstring string statement detected. Do not bypass the "
                "comment ban with stray string literals."
            ),
        )
        for node in ast.walk(tree)
        if (
            isinstance(node, ast.Expr)
            and id(node) not in doc_ids
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )
    ]
