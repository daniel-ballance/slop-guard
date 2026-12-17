"""Anti-gaming checks for test suites (skips, xfails, collection tampering, source scraping)."""

from __future__ import annotations

import ast

from slop_guard.checks.source_reads import SourceReads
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
        "unittest.skip",
        "unittest.skipIf",
        "unittest.skipUnless",
        "unittest.expectedFailure",
        "unittest.SkipTest",
        "self.skipTest",
    }
)
COLLECTION_TAMPER_NAMES = frozenset({"collect_ignore", "collect_ignore_glob"})


def _check_skip_or_scrape(
    rel: str,
    reads: SourceReads,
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
    if isinstance(node, ast.expr) and (source_tool := reads.detect(node, aliases)):
        findings.append(
            Finding(
                rule="no-source-scraping-tests",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=ast.unparse(node),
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
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {
        "pytest_collection_modifyitems",
        "pytest_ignore_collect",
    }:
        return [
            Finding(
                rule="no-test-collection-tampering",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=node.name,
                message="Tampering with pytest test collection is forbidden.",
            )
        ]
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return [
            Finding(
                rule="no-test-collection-tampering",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=target.id,
                message=f"Setting {target.id!r} to drop tests is forbidden.",
            )
            for target in targets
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
    reads = SourceReads(config.source_roots, sym_map)
    reads.collect(tree)
    for node in ast.walk(tree):
        sym = sym_map.get(id(node), "")
        findings.extend(_check_cross_test_import(rel, node, sym))
        findings.extend(_check_collection_tamper(rel, node, sym))
        findings.extend(_check_skip_or_scrape(rel, reads, node, aliases, sym))
    return findings
