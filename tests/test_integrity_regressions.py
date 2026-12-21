"""Regression probes for source paths, role enforcement, test proof and CLI output."""

import ast
import json
from pathlib import Path

import pytest

from slop_guard.adoption import assessment, provision
from slop_guard.adoption.inventory import active_disabled_rules, inspect_project
from slop_guard.adoption.setup import TASK_RUNNER
from slop_guard.checks import check_test_file
from slop_guard.cli import main
from slop_guard.config import REMOVED_RULES, SlopGuardConfig, parse_config_text
from slop_guard.doctor import run_doctor
from slop_guard.findings import RULE_CATALOG
from slop_guard.gates import evaluate_junit_xml, evaluate_mutmut_output
from slop_guard.scan import scan_repository

CONFIG = SlopGuardConfig(
    source_roots=("src", "global/pkg", "scripts/p/src", ".pi/skills/p/scripts", "flatpkg")
)


def _rules(text: str):
    return [
        f.rule for f in check_test_file("global/tests/test_app.py", text, ast.parse(text), CONFIG)
    ]


def test_execute_script_and_read_outputs_or_fixtures():
    text = """
from pathlib import Path
import runpy
ROOT = Path(__file__).resolve().parents[2]
def test_execute():
    path = ROOT / "scripts/p/src/p/main.py"
    runpy.run_path(str(path))
    subprocess.run([sys.executable, path])
def test_output(tmp_path):
    path = tmp_path / "output"
    path.read_text()
    (ROOT / "global/config.json").read_text()
    (Path(__file__).parent / "fixtures/report.json").read_bytes()
    (Path(__file__).parent / "fixtures/sample.py").read_text()
    open(Path(__file__).with_name("report.json")).read()
    backup.read_bytes()
    with open("src/accidental.py","w") as out:
        out.write("")
"""
    assert _rules(text) == []


@pytest.mark.parametrize(
    "code",
    [
        'for path in Path("src").rglob("*.py"):\n    path.read_text()',
        '[p.read_bytes() for p in Path("src").glob("*.py")]',
        'p=Path("src/p/app.py")\nopen(p).read()',
        'p=Path("src") / "x.py"\nq=p\nq.open("rb")',
        'import io\nio.open(file="src/p/main.py")',
        'from pathlib import Path as P\nP.read_bytes(P("src/app.py"))',
        'Path("src/p/tmp_path.py").read_text()',
        "origin=app.__file__\nPath(origin).read_bytes()",
        'SCRIPTS=Path(__file__).parents[2]/".pi/skills/p/scripts"\n(SCRIPTS/"refresh.py").read_bytes()',
        'open("flatpkg/model.py")',
        'Path(__file__).parent.parent.joinpath("pkg/model.py").read_text()',
        "from inspect import getsource as source\nsource(app)",
        'root=Path("src")\ndef test_scrape():\n    (root/"p/app.py").read_text()',
    ],
)
def test_read_of_actual_source_is_blocked(code: str):
    assert _rules(code) == ["no-source-scraping-tests"]


@pytest.mark.parametrize(
    "code",
    [
        'from unittest import skip as omit\n@omit("bad")\ndef test_missing(): pass',
        "import unittest\nraise unittest.SkipTest()",
        'self.skipTest("reason")',
        "import unittest as u\n@u.expectedFailure\ndef test_bad(): pass",
    ],
)
def test_unittest_skips(code: str):
    assert _rules(code) == ["no-unapproved-test-skip"]


@pytest.mark.parametrize(
    "code",
    [
        'collect_ignore: list[str]=["test_actual.py"]',
        'collect_ignore_glob += ["tests/*"]',
        "def pytest_ignore_collect(): return True",
    ],
)
def test_collection_controls(code: str):
    findings = check_test_file("conftest.py", code, ast.parse(code), CONFIG)
    assert [f.rule for f in findings] == ["no-test-collection-tampering"]


def test_domain_relative_imports_and_bootstrap(tmp_path: Path):
    src = tmp_path / "src/pkg"
    src.mkdir(parents=True)
    (src / "pure.py").write_text("from . import network\n")
    (src / "cli.py").write_text("import importlib\n__import__('os')\n")
    (src / "domain").mkdir()
    (src / "domain/model.py").write_text("from .types import Value\n")
    config = SlopGuardConfig(
        source_roots=("src",),
        domain_paths=("src/pkg/pure.py", "src/pkg/domain"),
        bootstrap_paths=("src/pkg/cli.py",),
    )
    assert [(v.path, v.rule) for v in scan_repository(tmp_path, config)] == [
        ("src/pkg/pure.py", "domain-purity")
    ]


@pytest.mark.parametrize(
    "text",
    [
        '[[waiver]]\nrule="no-hash-comments"\npath="pkg"\nreason=false\nexpires=2099-01-01',
        '[[waiver]]\nrule="x"\npath="pkg"\nreason=""\nexpires=2099-01-01',
        '[[waiver]]\nrule="x"\npath="pkg"\nreason="why"\nexpires=20990101',
        "[[waivers]]",
        '[[waiver]]\nrule="x"\nexpires="not a date"\npath="pkg"\nreason="why"',
    ],
)
def test_malformed_waivers_rejected(text: str):
    with pytest.raises((ValueError, TypeError)):
        parse_config_text(None, waivers_text=text)


def test_no_disabled_rules_or_waiver_can_suppress_parse_errors(tmp_path: Path, capsys):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/x.py").write_text("x = (\n")
    (tmp_path / "slop-guard.toml").write_text('[python]\ndisabled_rules=["syntax-error"]')
    (tmp_path / "waivers.toml").write_text(
        '[[waiver]]\nrule="syntax-error"\nreason="why"\npath="src"\nexpires=2099-01-01'
    )
    assert main(["check", str(tmp_path), "--json"]) == 1
    out = capsys.readouterr()
    assert not out.err
    payload = json.loads(out.out)
    assert payload["waived_count"] == 0
    assert payload["violations"][0]["rule"] == "syntax-error"


@pytest.mark.parametrize(
    "policy",
    ["python=false", '[python]\nsource_roots=["../outside"]', '[python]\nrequired_version=""'],
)
def test_invalid_policy(policy: str):
    with pytest.raises((TypeError, ValueError)):
        parse_config_text(None, slop_guard_toml_text=policy)


def test_required_version_names_effective_policy(tmp_path: Path, capsys):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/main.py").write_text("x=1")
    policy = tmp_path / "slop-guard.toml"
    policy.write_text('[python]\nrequired_version="999"')
    assert main(["check", str(tmp_path), "--json"]) == 1
    item = json.loads(capsys.readouterr().out)["violations"][0]
    assert (item["rule"], item["path"]) == ("engine-version-mismatch", policy.name)
    policy.write_text('[python]\nrequired_version=">=0.1"')
    assert main(["check", str(tmp_path)]) == 0


@pytest.mark.parametrize(
    "args",
    [
        ["check", "--min-tests", "10"],
        ["check", "--mutmut-min-score", ".6"],
        ["check", "--mutmut-results", "absent"],
        ["explain", "unknown"],
        ["doctor", "absent"],
    ],
)
def test_usage_and_io_errors_are_structured(tmp_path: Path, monkeypatch, capsys, args):
    monkeypatch.chdir(tmp_path)
    assert main(args) == 2
    result = capsys.readouterr()
    assert result.err
    assert not result.out
    assert "Traceback" not in result.err
    assert main([*args, "--json"]) == 2
    result = capsys.readouterr()
    assert not result.err
    assert json.loads(result.out)["error"]


def test_mutmut_real_rows_and_fake_success():
    lines = [f"    pareto.boundaries.x_unique__mutmut_{i}: killed" for i in range(7)]
    lines.extend(f"    pareto.boundaries.x_timestamp__mutmut_{i}: survived" for i in range(6))
    summary, failures = evaluate_mutmut_output("\n".join(lines), min_score=0.53)
    assert (summary.killed, summary.total, failures) == (7, 13, [])
    lines.extend([lines[0], "m.x: survived: killed", "malformed"])
    summary, failures = evaluate_mutmut_output("\n".join(lines), min_score=0.1)
    assert (summary.other, summary.total) == (3, 16)
    assert failures[0].rule == "mutmut-other"


def test_mutation_catalog_and_gate_results_agree(capsys):
    for raw in ("", "m: timeout", "m: no tests", "m: not checked", "m: survived"):
        for f in evaluate_mutmut_output(raw)[1]:
            assert f.blocking
            assert main(["explain", f.rule, "--json"]) == 0
            assert not json.loads(capsys.readouterr().out)["grandfatherable"]
    assert not RULE_CATALOG["shim-unknown-package"].grandfatherable


def test_unittest_subtest_discrepancy_and_anonymous_junit_cases(tmp_path: Path):
    report = tmp_path / "results.xml"
    report.write_text('<testsuite tests="4"><testcase name="one"/></testsuite>')
    summary, findings = evaluate_junit_xml(report)
    assert (summary.tests, findings) == (1, [])
    for xml in (
        '<testsuite tests="4"/>',
        '<testsuite tests="1"><testcase name="one"/><testcase name="two"/></testsuite>',
        '<testsuite tests="2"><testcase/><testcase/></testsuite>',
    ):
        report.write_text(xml)
        assert evaluate_junit_xml(report)[1][0].rule == "junit-inconsistent-counts"
    report.write_text('<testsuite><testcase name="ok"/><skipped/></testsuite>')
    assert "junit-skipped-tests" in {v.rule for v in evaluate_junit_xml(report)[1]}


def test_aliased_reader_and_cli_path_link(tmp_path: Path, capsys):
    assert _rules('read = Path("src/p/app.py").read_text\nread()') == ["no-source-scraping-tests"]
    (tmp_path / "link").symlink_to(tmp_path / "src", target_is_directory=True)
    (tmp_path / "src").mkdir()
    assert main(["check", str(tmp_path / "link"), "--json"]) == 2
    assert "symlink" in json.loads(capsys.readouterr().out)["error"]


def test_repeated_junit_reports_have_independent_floors(tmp_path: Path, capsys):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("x=1")
    a, b = tmp_path / "pareto.xml", tmp_path / "global.xml"
    a.write_text('<testsuite tests="1"><testcase name="a"/></testsuite>')
    b.write_text('<testsuite tests="1"><testcase name="b"/></testsuite>')
    args = ["check", str(tmp_path), "--json", "--junit", str(a), "--junit", str(b)]
    assert main([*args, "--min-tests", "2", "--min-tests", "1"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["violations"][0]["path"] == a.name
    assert set(payload["gates"]["junit_reports"]) == {str(a), str(b)}
    assert main(args) == 0
    assert main([*args, "--min-tests", "1"]) == 2
    assert main([*args, "--junit", str(a)]) == 2


def test_second_mutation_report_cannot_silently_replace_first(tmp_path: Path, capsys):
    assert (
        main(
            [
                "check",
                str(tmp_path),
                "--mutmut-results",
                "bad",
                "--mutmut-results",
                "good",
                "--json",
            ]
        )
        == 2
    )
    assert "only one" in json.loads(capsys.readouterr().out)["error"]


def test_shim_count_is_unrestricted_even_with_legacy_policy(tmp_path: Path):
    shim = tmp_path / "src/pkg/_shims"
    shim.mkdir(parents=True)
    for index in range(8):
        (shim / f"compat{index}.pyi").write_text(
            '"""SHIM(pkg): gap\nRemove when: review-by: 2099-01-01"""'
        )
    policy = '[python]\nshim_paths=["src/pkg/_shims"]\n'
    for text in (policy, policy + "max_shim_files=0"):
        assert not scan_repository(tmp_path, parse_config_text(None, slop_guard_toml_text=text))


def test_junit_result_skipped(tmp_path):
    report = tmp_path / "results.xml"
    report.write_text('<testsuite><testcase name="x" status="run" result="skipped"/></testsuite>')
    assert "junit-skipped-tests" in {v.rule for v in evaluate_junit_xml(report)[1]}


def test_removed_rules_invariants_doctor_warning_and_adoption_handling(tmp_path: Path):
    assert REMOVED_RULES.isdisjoint(RULE_CATALOG)
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\nmax_function_loc = 60\n'
        'disabled_rules = ["shim-budget-exceeded"]\n'
        f"[python-verification]\nrunner = {json.dumps(TASK_RUNNER)}\n",
        encoding="utf-8",
    )
    report = run_doctor(tmp_path)
    assert (
        "Removed rule 'shim-budget-exceeded' in disabled_rules; remove this entry. "
        "Shim retirement checks still apply."
    ) in report.warnings

    assert not active_disabled_rules({})
    assert not active_disabled_rules({"disabled_rules": []})
    assert not active_disabled_rules({"disabled_rules": ["shim-budget-exceeded"]})
    assert active_disabled_rules({"disabled_rules": ["max-file-loc"]})
    assert active_disabled_rules({"disabled_rules": ["shim-budget-exceeded", "unknown"]})
    assert active_disabled_rules({"disabled_rules": "bad"})
    assert active_disabled_rules({"disabled_rules": [123]})

    project = inspect_project(tmp_path)
    assert "shape" in assessment._configured(project, "python")
    policy_text = (tmp_path / "slop-guard.toml").read_text(encoding="utf-8")
    tasks_text = '[python]\nsuite = ["pytest"]\n[python.checks]\n[python.reports]\n'
    _, updated_tasks = provision._extend(project, "python", policy_text, tasks_text, [])
    assert "challenge.static" in updated_tasks

    (tmp_path / "slop-guard.toml").write_text(
        policy_text.replace("shim-budget-exceeded", "max-file-loc"), encoding="utf-8"
    )
    active_project = inspect_project(tmp_path)
    assert "shape" not in assessment._configured(active_project, "python")
    active_report = run_doctor(tmp_path)
    assert not any("Removed rule" in w for w in active_report.warnings)
