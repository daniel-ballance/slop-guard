"""Regressions for static test read budgets and cyclic bindings."""

import ast

import pytest

from slop_guard.checks import check_test_file
from slop_guard.cli import main
from slop_guard.config import SlopGuardConfig
from slop_guard.ratchet import diff_findings


def _findings(code):
    return check_test_file(
        "tests/test_x.py", code, ast.parse(code), SlopGuardConfig(source_roots=("src",))
    )


def test_cycle_results_never_poison_other_uses():
    code = """
from pathlib import Path
import pytest

def test_skip_poison():
    if False:
        a = b
    if True:
        a = pytest
        b = a
    a.approx(1)
    b.skip("silently skipped!")
    assert False

def test_read_poison():
    if False:
        a = b
        Path("fixtures", a).read_text()
    if True:
        a = "src/app.py"
        b = a
    assert "SECRET" in Path(b).read_text()
"""
    assert {(v.symbol, v.rule) for v in _findings(code)} == {
        ("test_skip_poison", "no-unapproved-test-skip"),
        ("test_read_poison", "no-source-scraping-tests"),
    }


START = "p=Path('src/app.py')\n"
PRODUCT = "Path(a) / a / a / a / a / a / a"
ITEMS = [f"d{i}" for i in range(65)]


@pytest.mark.parametrize(
    "code",
    [
        START + f"if x: p = Path({'a' * 4100!r})\np.read_text()",
        START + f"if x: a = '0' if x else '1'; p = {PRODUCT}\np.read_text()",
        f"a = '0' if x else '1'\n(Path('src/app.py') if True else ({PRODUCT})).read_text()",
        "items=[Path('src/app.py'),"
        + ",".join(f"Path('{x}')" for x in ITEMS)
        + "]\nlist(map(Path.read_text,items))",
        START + f"if False:\n for x in {ITEMS!r}: p = Path(x)\np.read_text()",
    ],
)
def test_source_wins_over_path_cap(code):
    assert [v.rule for v in _findings(code)] == ["no-source-scraping-tests"]


@pytest.mark.parametrize("items", [ITEMS, ["a" * 4100]])
def test_unresolved_is_grandfatherable(items):
    findings = _findings(f"paths = {items!r}\nopen(paths)\nopen(paths)\nopen('fixtures/data.json')")
    assert [(v.line, v.rule, v.blocking) for v in findings] == [
        (2, "unresolved-test-read", False),
        (3, "unresolved-test-read", False),
    ]
    assert diff_findings(findings, findings).grandfathered_count == 2
    assert main(["explain", "unresolved-test-read"]) == 0


@pytest.mark.parametrize("ext", [".md", ".toml", ".json", "", ".py", ".pyi"])
def test_only_python_read_targets(ext):
    assert bool(_findings(f"open('src/file{ext}')")) == (ext in {".py", ".pyi"})


def test_oversized_literal_product_does_not_allocate_or_pass():
    (finding,) = _findings("Path('x' * 10_000_000_000).read_text()")
    assert finding.rule == "unresolved-test-read"
