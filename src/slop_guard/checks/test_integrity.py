"""Anti-gaming checks for test suites (skips, xfails, collection tampering, source scraping)."""

from __future__ import annotations

import ast
from pathlib import Path

from slop_guard.checks.bindings import Bindings
from slop_guard.checks.collection import collection_controls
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
    before = reads.budget.truncations
    source_tool = reads.detect(node)
    if source_tool or before != reads.budget.truncations:
        findings.append(
            Finding(
                rule="no-source-scraping-tests" if source_tool else "unresolved-test-read",
                path=rel,
                line=node.lineno,
                symbol=sym,
                fingerprint=ast.unparse(node),
                message=f"Tests must verify behavior, not scrape source via {source_tool}."
                if source_tool
                else "Test read exceeds the static path budget. Simplify the path expression.",
            )
        )
    return findings


def _import_names(rel: str, node: ast.ImportFrom | ast.Import) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    mod = node.module or ""
    if node.level:
        parent = Path(rel).parts[: -node.level]
        mod = ".".join((*parent, mod)).rstrip(".")
    return [mod, *(f"{mod}.{alias.name}".lstrip(".") for alias in node.names)]


def _check_cross_test_import(
    rel: str, node: ast.AST, sym: str, modules: frozenset[str]
) -> list[Finding]:
    if not isinstance(node, (ast.ImportFrom, ast.Import)):
        return []
    package = ".".join(Path(rel).parent.parts)
    return [
        Finding(
            rule="no-cross-test-import",
            path=rel,
            line=node.lineno,
            symbol=sym,
            fingerprint=name,
            message=f"Tests must not import other test modules ({name}).",
        )
        for name in _import_names(rel, node)
        if name in modules
        or ((isinstance(node, ast.Import) or not node.level) and f"{package}.{name}" in modules)
    ]


def _check_collection_tamper(
    rel: str, tree: ast.Module, bindings: Bindings, config: SlopGuardConfig, *, plugin: bool
) -> list[Finding]:
    return [
        Finding(
            rule="no-test-collection-tampering",
            blocking=True,
            path=rel,
            line=getattr(node, "lineno", 1),
            symbol=bindings.symbols[id(node)],
            fingerprint=name,
            message=(
                f"Test collection or execution control {name!r} is forbidden. "
                f'To accept it, an owner adds "{name}" to allowed_pytest_hooks '
                "in the slop-guard policy."
            ),
        )
        for node, name in collection_controls(
            tree,
            bindings,
            conftest=Path(rel).name == "conftest.py",
            plugin=plugin,
            allowed=config.allowed_pytest_hooks,
        )
        if name not in config.allowed_pytest_hooks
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
                target=config.max_test_file_loc,
                message=f"Test file has {line_count} lines (cap {config.max_test_file_loc}).",
            )
        )
    exempt = rel in config.guardrails_test_exempt_paths

    bindings = Bindings(tree)
    findings.extend(
        _check_collection_tamper(rel, tree, bindings, config, plugin=rel in config.plugin_files)
    )
    roots = config.source_roots
    if root is not None:
        roots = (*roots, *((root / r).as_posix() for r in roots))
    reads = SourceReads(roots, bindings, rel)
    for node in ast.walk(tree):
        sym = bindings.symbols.get(id(node), "")
        if not exempt:
            findings.extend(_check_cross_test_import(rel, node, sym, config.test_modules))
            findings.extend(_check_skip_or_scrape(rel, reads, node, sym))
    return findings
