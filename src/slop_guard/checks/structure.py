"""Anti-monolith structure, junk-drawer naming, and cross-file clone checks."""

from __future__ import annotations

import ast
from pathlib import Path

from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding
from slop_guard.syntax import FUNCTIONS, build_symbol_map, nesting_depth, short_hash

BANNED_JUNK_NAMES = frozenset(
    {"common.py", "helper.py", "helpers.py", "misc.py", "util.py", "utils.py"}
)
BANNED_JUNK_SUFFIXES = ("_util.py", "_utils.py", "_helper.py", "_helpers.py")
BANNED_JUNK_DIRS = frozenset({"helpers", "utils"})


def is_junk_module(rel: str) -> bool:
    """Return True if rel uses a banned grab-bag filename or directory segment."""
    path = Path(rel)
    if path.name in BANNED_JUNK_NAMES or path.name.endswith(BANNED_JUNK_SUFFIXES):
        return True
    return any(part in BANNED_JUNK_DIRS for part in path.parts[:-1])


def _check_function_shape(
    rel: str,
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    sym: str,
    config: SlopGuardConfig,
) -> list[Finding]:
    if node.end_lineno is None:
        return []
    findings: list[Finding] = []
    start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    fn_loc = node.end_lineno - start + 1
    if fn_loc > config.max_function_loc:
        findings.append(
            Finding(
                rule="max-function-loc",
                path=rel,
                line=node.lineno,
                symbol=sym,
                metric_value=fn_loc,
                target=config.max_function_loc,
                message=(
                    f"Function {sym!r} is {fn_loc} lines (cap {config.max_function_loc}). "
                    "Decompose into focused steps."
                ),
            )
        )
    depth = nesting_depth(node)
    if depth > config.max_nesting_depth:
        findings.append(
            Finding(
                rule="max-nesting-depth",
                path=rel,
                line=node.lineno,
                symbol=sym,
                metric_value=depth,
                target=config.max_nesting_depth,
                message=(
                    f"Function {sym!r} reaches nesting depth {depth} "
                    f"(cap {config.max_nesting_depth}). Use early returns or helpers."
                ),
            )
        )
    return findings


def _check_class_shape(
    rel: str,
    node: ast.ClassDef,
    sym: str,
    config: SlopGuardConfig,
) -> list[Finding]:
    public_methods = [
        item for item in node.body if isinstance(item, FUNCTIONS) and not item.name.startswith("_")
    ]
    if len(public_methods) <= config.max_public_methods:
        return []
    return [
        Finding(
            rule="max-class-methods",
            path=rel,
            line=node.lineno,
            symbol=sym,
            metric_value=len(public_methods),
            target=config.max_public_methods,
            message=(
                f"Class {sym!r} has {len(public_methods)} public methods "
                f"(cap {config.max_public_methods}). Extract collaborators."
            ),
        )
    ]


def check_size_and_structure(
    rel: str,
    text: str,
    tree: ast.Module,
    config: SlopGuardConfig,
) -> list[Finding]:
    """Enforce junk-drawer naming, file/function LOC, nesting depth, and class method caps."""
    findings: list[Finding] = []
    sym_map = build_symbol_map(tree)
    if is_junk_module(rel):
        findings.append(
            Finding(
                rule="no-junk-drawer-module",
                path=rel,
                line=1,
                fingerprint=rel,
                message=(
                    f"Junk-drawer module path {rel!r} is banned. Name modules by cohesive "
                    "domain responsibility."
                ),
            )
        )
    line_count = len(text.splitlines())
    if line_count > config.max_file_loc:
        findings.append(
            Finding(
                rule="max-file-loc",
                path=rel,
                line=line_count,
                metric_value=line_count,
                target=config.max_file_loc,
                message=(
                    f"File has {line_count} lines (cap {config.max_file_loc}). Extract "
                    "cohesive collaborator modules by responsibility."
                ),
            )
        )
    for node in ast.walk(tree):
        if isinstance(node, FUNCTIONS):
            findings.extend(
                _check_function_shape(rel, node, sym_map.get(id(node), node.name), config)
            )
        elif isinstance(node, ast.ClassDef):
            findings.extend(_check_class_shape(rel, node, sym_map.get(id(node), node.name), config))
    return findings


def check_duplication(file_texts: dict[str, str], config: SlopGuardConfig) -> list[Finding]:
    """Detect duplicated normalized code windows across distinct source modules."""
    window_size = config.clone_window_lines
    min_len = config.min_clone_line_length
    seen: dict[tuple[str, ...], tuple[str, int]] = {}
    reported_blocks: set[tuple[str, str]] = set()
    findings: list[Finding] = []

    for rel, text in sorted(file_texts.items()):
        normalized = [
            (idx, stripped)
            for idx, raw in enumerate(text.splitlines(), 1)
            if (stripped := raw.strip())
            and not stripped.startswith(("import ", "from ", '"""', "'''"))
            and len(stripped) >= min_len
        ]
        pos = 0
        limit = max(0, len(normalized) - window_size + 1)
        while pos < limit:
            window = tuple(line for _, line in normalized[pos : pos + window_size])
            first_line = normalized[pos][0]
            prev = seen.get(window)
            if prev is None:
                seen[window] = (rel, first_line)
                pos += 1
                continue
            prev_rel, prev_line = prev
            block_hash = short_hash("\n".join(window))
            if prev_rel != rel and (rel, block_hash) not in reported_blocks:
                reported_blocks.add((rel, block_hash))
                findings.append(
                    Finding(
                        rule="no-duplicate-blocks",
                        path=rel,
                        line=first_line,
                        fingerprint=block_hash,
                        message=(
                            f"Duplicated {window_size}-line code block matches "
                            f"{prev_rel}:{prev_line}. Extract a shared cohesive collaborator."
                        ),
                    )
                )
                pos += window_size
            else:
                pos += 1
    return findings
