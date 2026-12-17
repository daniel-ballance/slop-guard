"""Anti-gaming checks for test suites (skips, xfails, collection tampering, source scraping)."""

from __future__ import annotations

import ast

from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding
from slop_guard.syntax import build_aliases, build_symbol_map, dotted_name

SKIP_TARGETS = frozenset(
    {
        "pytest.importorskip",
        "pytest.mark.skip",
        "pytest.mark.skipif",
        "pytest.mark.xfail",
        "pytest.skip",
        "pytest.skip.Exception",
        "pytest.xfail",
    }
)
SCRAPE_CALLS = frozenset(
    {
        "inspect.getfile",
        "inspect.getsource",
        "inspect.getsourcefile",
        "inspect.getsourcelines",
    }
)
COLLECTION_TAMPER_NAMES = frozenset({"collect_ignore", "collect_ignore_glob"})


def _is_open_dunder_file(node: ast.Call, aliases: dict[str, str]) -> bool:
    if dotted_name(node.func, aliases) not in {"open", "builtins.open"} or not node.args:
        return False
    return any(
        (isinstance(sub, ast.Attribute) and sub.attr == "__file__")
        or (isinstance(sub, ast.Name) and sub.id == "__file__")
        for sub in ast.walk(node.args[0])
    )


def _is_source_read_attr(node: ast.Attribute, text: str) -> bool:
    if node.attr not in {"read_text", "read_bytes"}:
        return False
    receiver = ast.unparse(node.value)
    if "tmp_path" in receiver:
        return False
    return (
        "src" in receiver
        or "__file__" in receiver
        or "src/" in text
        or '"src"' in text
        or "'src'" in text
        or "__file__" in text
    )


def _check_skip_or_scrape(
    rel: str,
    text: str,
    node: ast.AST,
    aliases: dict[str, str],
    sym: str,
) -> list[Finding]:
    findings: list[Finding] = []
    if isinstance(node, (ast.Attribute, ast.Name)):
        dotted = dotted_name(node, aliases)
        if dotted in SKIP_TARGETS:
            findings.append(
                Finding(
                    rule="no-unapproved-test-skip",
                    path=rel,
                    line=node.lineno,
                    symbol=sym,
                    fingerprint=dotted,
                    message=f"{dotted} is blocked by default to prevent silent test weakening.",
                )
            )
    if isinstance(node, ast.Attribute) and _is_source_read_attr(node, text):
        findings.append(
            Finding(
                rule="no-source-scraping-tests",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=node.attr,
                message="Behavioral tests must not read production source files.",
            )
        )
    if isinstance(node, ast.Call):
        called = dotted_name(node.func, aliases)
        if called in SCRAPE_CALLS or _is_open_dunder_file(node, aliases):
            source_tool = called or "open"
            findings.append(
                Finding(
                    rule="no-source-scraping-tests",
                    path=rel,
                    line=node.lineno,
                    symbol=sym,
                    fingerprint=source_tool,
                    message=f"Tests must verify behavior, not scrape source via {source_tool}.",
                )
            )
    return findings


def _check_cross_test_import(rel: str, node: ast.AST, sym: str) -> list[Finding]:
    if isinstance(node, ast.Import):
        return [
            Finding(
                rule="no-cross-test-import",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=alias.name,
                message=f"Tests must not import other test modules ({alias.name}).",
            )
            for alias in node.names
            if any(part.startswith("test_") for part in alias.name.split("."))
        ]
    if isinstance(node, ast.ImportFrom):
        mod = node.module or ""
        if any(part.startswith("test_") for part in mod.split(".")) or any(
            a.name.startswith("test_") for a in node.names
        ):
            return [
                Finding(
                    rule="no-cross-test-import",
                    path=rel,
                    line=node.lineno,
                    symbol=sym,
                    fingerprint=mod or "test_import",
                    message=f"Tests must not import other test modules ({mod}).",
                )
            ]
    return []


def _check_collection_tamper(rel: str, node: ast.AST, sym: str) -> list[Finding]:
    if isinstance(node, ast.FunctionDef) and node.name == "pytest_collection_modifyitems":
        return [
            Finding(
                rule="no-test-collection-tampering",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint="pytest_collection_modifyitems",
                message="Tampering with pytest test collection is forbidden.",
            )
        ]
    if isinstance(node, ast.Assign):
        return [
            Finding(
                rule="no-test-collection-tampering",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=target.id,
                message=f"Setting {target.id!r} to drop tests is forbidden.",
            )
            for target in node.targets
            if isinstance(target, ast.Name) and target.id in COLLECTION_TAMPER_NAMES
        ]
    return []


def check_test_file(
    rel: str,
    text: str,
    tree: ast.Module,
    config: SlopGuardConfig,
) -> list[Finding]:
    """Enforce test LOC cap and anti-gaming checks on a single test file."""
    findings: list[Finding] = []
    line_count = len(text.splitlines())
    if line_count > config.max_test_file_loc:
        findings.append(
            Finding(
                rule="max-test-file-loc",
                path=rel,
                line=line_count,
                metric_value=line_count,
                message=f"Test file has {line_count} lines (cap {config.max_test_file_loc}).",
            )
        )
    if rel in set(config.guardrails_test_exempt_paths):
        return findings

    aliases = build_aliases(tree)
    sym_map = build_symbol_map(tree)
    for node in ast.walk(tree):
        sym = sym_map.get(id(node), "")
        findings.extend(_check_cross_test_import(rel, node, sym))
        findings.extend(_check_collection_tamper(rel, node, sym))
        findings.extend(_check_skip_or_scrape(rel, text, node, aliases, sym))
    return findings
