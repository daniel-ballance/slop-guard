"""Anti-gaming checks for test suites (skips, xfails, collection tampering, source scraping)."""

from __future__ import annotations

import ast
from pathlib import Path

from slop_guard.checks.bindings import Bindings
from slop_guard.checks.collection import collection_control
from slop_guard.checks.path_literals import UnresolvedPathError
from slop_guard.checks.source_reads import SourceReads
from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding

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
        "pytest.exit",
        "_pytest.outcomes.exit",
        "_pytest.outcomes.skip",
        "_pytest.outcomes.xfail",
        "_pytest.outcomes.importorskip",
        "_pytest.outcomes.Skipped",
        "_pytest.outcomes.XFailed",
        "_pytest.outcomes.Exit",
        "_pytest.mark.MARK_GEN",
    }
)


def _skip(node: ast.expr, bindings: Bindings) -> str:
    if isinstance(node, ast.Attribute) and node.attr == "skipTest" and node in bindings.callees:
        return "skipTest"
    for name in sorted(bindings.names(node)):
        if name.endswith(".skipTest") and node in bindings.callees:
            return "skipTest"
        if name.replace("unittest.case.", "unittest.") in SKIP_TARGETS:
            return name
    return ""


def _check_skip_or_scrape(
    rel: str,
    reads: SourceReads,
    node: ast.AST,
    sym: str,
) -> list[Finding]:
    findings: list[Finding] = []
    if not isinstance(node, ast.expr):
        return findings
    if dotted := _skip(node, reads.bindings):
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
    try:
        source_tool = reads.detect(node)
    except UnresolvedPathError:
        return findings
    if source_tool:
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


def _check_collection_tamper(
    rel: str, node: ast.AST, bindings: Bindings, sym: str, config: SlopGuardConfig
) -> list[Finding]:
    if not (name := collection_control(node, bindings, config.allowed_pytest_hooks)):
        return []
    return [
        Finding(
            rule="no-test-collection-tampering",
            blocking=True,
            path=rel,
            line=getattr(node, "lineno", 1),
            symbol=sym,
            fingerprint=name,
            message=f"Test collection or execution control {name!r} is forbidden.",
        )
    ]


def check_test_file(
    rel: str,
    text: str,
    tree: ast.Module,
    config: SlopGuardConfig,
    *,
    root: Path | None = None,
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
    exempt = rel in config.guardrails_test_exempt_paths

    bindings = Bindings(tree)
    roots = config.source_roots
    if root is not None:
        roots = (*roots, *((root / r).as_posix() for r in roots))
    reads = SourceReads(roots, bindings, rel)
    for node in ast.walk(tree):
        sym = bindings.symbols.get(id(node), "")
        findings.extend(_check_collection_tamper(rel, node, bindings, sym, config))
        if not exempt:
            findings.extend(_check_cross_test_import(rel, node, sym))
            findings.extend(_check_skip_or_scrape(rel, reads, node, sym))
    return findings
