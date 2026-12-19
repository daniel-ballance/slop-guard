"""Inline `#` comment ban and bare non-docstring string comment checks."""

from __future__ import annotations

import ast
import io
import re
import tokenize

from slop_guard.findings import Finding
from slop_guard.syntax import build_symbol_map, docstring_expr_ids, short_hash, symbol_at_line

_DIRECTIVE = re.compile(
    r"\b(?:noqa|nosec|no[ -]cover|no[ -]branch|pragma|no[ -]mutate|"
    r"(?:type|ty|pyright|mypy|ruff|pylint|coverage|fmt|isort|mutmut|flake8|bandit)\s*:)",
    re.IGNORECASE,
)


def check_comments(
    rel: str, text: str, tree: ast.Module | None, *, preserve_directives: bool = False
) -> list[Finding]:
    """Reject inline `#` comments in source files."""
    findings: list[Finding] = []
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type == tokenize.COMMENT:
            line = tok.start[0]
            sym = symbol_at_line(tree, line) if tree is not None else ""
            directive = preserve_directives and bool(_DIRECTIVE.search(tok.string))
            findings.append(
                Finding(
                    rule="no-hash-comments",
                    blocking=directive,
                    path=rel,
                    line=line,
                    symbol=sym,
                    fingerprint=short_hash(tok.string.strip()),
                    message=(
                        "Remove the inline directive and fix the underlying issue."
                        if directive
                        else f"Hash comment {tok.string!r} is banned in source files. "
                        "Use names, types or docstrings even in shims."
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
