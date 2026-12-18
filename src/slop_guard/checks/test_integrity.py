"""Anti-gaming checks for test suites (skips, xfails, collection tampering, source scraping)."""

from __future__ import annotations

import ast
from pathlib import Path

from slop_guard.checks.bindings import Bindings, assignment_name, assignments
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
    }
)
COLLECTION_TAMPER_NAMES = frozenset(
    {
        "collect_ignore",
        "collect_ignore_glob",
        "load_tests",
        "pytest_collection_modifyitems",
        "pytest_collection_finish",
        "pytest_ignore_collect",
        "pytest_collect_directory",
        "pytest_collect_file",
        "pytest_pycollect_makeitem",
        "pytest_runtest_protocol",
        "pytest_runtest_call",
        "pytest_runtest_makereport",
        "pytest_configure",
    }
)


def _skip(node: ast.expr, bindings: Bindings) -> str:
    if isinstance(node, ast.Attribute) and node.attr == "skipTest" and node in bindings.callees:
        return "skipTest"
    for name in sorted(bindings.names(node)):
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
    if isinstance(node, ast.expr) and (dotted := _skip(node, reads.bindings)):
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
    if isinstance(node, ast.expr) and (source_tool := reads.detect(node)):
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


def _empty_parameters(node: ast.Call, bindings: Bindings) -> bool:
    if "pytest.mark.parametrize" not in bindings.names(node.func):
        return False
    values = (
        node.args[1]
        if len(node.args) > 1
        else next((kw.value for kw in node.keywords if kw.arg == "argvalues"), None)
    )
    return isinstance(values, (ast.List, ast.Tuple)) and not values.elts


def _control(node: ast.AST, bindings: Bindings) -> str:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return node.name if node.name in COLLECTION_TAMPER_NAMES else ""
    if isinstance(node, ast.Call) and _empty_parameters(node, bindings):
        return "empty parametrization"
    for target, value in assignments(node):
        name = assignment_name(target)
        if name in COLLECTION_TAMPER_NAMES:
            return name
        if name == "__test__" and isinstance(value, ast.Constant) and value.value is False:
            return name
    return ""


def _check_collection_tamper(
    rel: str, node: ast.AST, bindings: Bindings, sym: str
) -> list[Finding]:
    if not (name := _control(node, bindings)):
        return []
    return [
        Finding(
            rule="no-test-collection-tampering",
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
    if rel in set(config.guardrails_test_exempt_paths):
        return findings

    bindings = Bindings(tree)
    roots = config.source_roots
    if root is not None:
        roots = (*roots, *((root / r).as_posix() for r in roots))
    reads = SourceReads(roots, bindings, rel)
    for node in ast.walk(tree):
        sym = bindings.symbols.get(id(node), "")
        findings.extend(_check_cross_test_import(rel, node, sym))
        findings.extend(_check_collection_tamper(rel, node, bindings, sym))
        findings.extend(_check_skip_or_scrape(rel, reads, node, sym))
    return findings
