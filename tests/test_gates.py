"""Unit tests for JUnit zero-skip/count gates and total-denominator mutmut accounting."""

from pathlib import Path

from slop_guard.cli import main
from slop_guard.gates import evaluate_junit_xml, evaluate_mutmut_output


def _make_cases(count: int, *, skipped: int = 0, failures: int = 0) -> str:
    items: list[str] = []
    for idx in range(count):
        if idx < skipped:
            items.append(f'<testcase classname="t" name="case_{idx}"><skipped/></testcase>')
        elif idx < skipped + failures:
            items.append(f'<testcase classname="t" name="case_{idx}"><failure msg="x"/></testcase>')
        else:
            items.append(f'<testcase classname="t" name="case_{idx}"/>')
    return "".join(items)


def test_junit_gate_enforces_zero_skips_and_floor(tmp_path: Path):
    good = tmp_path / "good.xml"
    good.write_text(
        f'<testsuite tests="42" skipped="0" failures="0" errors="0">{_make_cases(42)}</testsuite>',
        encoding="utf-8",
    )
    summary, findings = evaluate_junit_xml(good, min_tests=40)
    assert summary.tests == 42
    assert findings == []

    bad = tmp_path / "bad.xml"
    bad.write_text(
        '<testsuite tests="10" skipped="2" failures="1" errors="0">'
        f"{_make_cases(10, skipped=2, failures=1)}</testsuite>",
        encoding="utf-8",
    )
    _, bad_findings = evaluate_junit_xml(bad, min_tests=40)
    rules = {f.rule for f in bad_findings}
    assert {"junit-test-count-drop", "junit-skipped-tests", "junit-test-failures"} == rules


def test_mutmut_gate_counts_no_tests_and_rejects_timeouts():
    passing = "\n".join([*(f"m.x_{i}: killed" for i in range(9)), "m.x_9: survived"])
    summary, findings = evaluate_mutmut_output(passing, min_score=0.80)
    assert summary.score == 0.9
    assert findings == []

    with_untested = "\n".join(
        [
            *(f"m.k_{i}: killed" for i in range(8)),
            "m.s_0: survived",
            *(f"m.n_{i}: no tests" for i in range(10)),
        ]
    )
    bad_summary, bad_findings = evaluate_mutmut_output(with_untested, min_score=0.80)
    assert bad_summary.total == 19
    assert bad_summary.score < 0.5
    rules = {f.rule for f in bad_findings}
    assert {"mutmut-no-tests", "mutmut-score-below-threshold"} <= rules

    _, zero_findings = evaluate_mutmut_output("", min_score=0.80)
    assert zero_findings[0].rule == "mutmut-zero-mutants"


def test_mutmut_identity_ignores_padding():
    summary, findings = evaluate_mutmut_output("x__mutmut_1: killed\nx__mutmut_1 : killed")
    assert summary.killed == 1
    assert "mutmut-other" in {f.rule for f in findings}


def test_junit_duplicate_across_suites(tmp_path):
    path = tmp_path / "report.xml"
    suite = '<testsuite><testcase classname="x" name="y"/></testsuite>'
    path.write_text(f"<testsuites>{suite}{suite}</testsuites>")
    assert "junit-inconsistent-counts" in {f.rule for f in evaluate_junit_xml(path)[1]}


def test_junit_disabled_and_skipped_suites(tmp_path):
    path = tmp_path / "report.xml"
    for attrs in ('disabled="5"', 'status="skipped"'):
        path.write_text(f'<testsuite {attrs}><testcase name="ok"/></testsuite>')
        assert "junit-skipped-tests" in {f.rule for f in evaluate_junit_xml(path)[1]}


def test_junit_cdata_is_text(tmp_path):
    path = tmp_path / "report.xml"
    path.write_text(
        '<testsuite><testcase name="ok"><system-out><![CDATA[<!DOCTYPE html>]]>'
        "</system-out></testcase></testsuite>"
    )
    assert evaluate_junit_xml(path)[1] == []


def test_report_io_errors_and_hardlinks(tmp_path):
    report = tmp_path / "report.xml"
    duplicate = tmp_path / "hardlink.xml"
    report.write_text('<testsuite><testcase name="ok"/></testsuite>')
    duplicate.hardlink_to(report)
    for args in (
        ["--junit", ""],
        ["--junit", str(tmp_path / "gone")],
        ["--mutmut-results", ""],
        ["--mutmut-results", str(tmp_path / "gone")],
        ["--junit", str(report), "--junit", str(duplicate)],
    ):
        assert main(["check", str(tmp_path), *args]) == 2


def test_junit_accepts_pytest_subtest_totals(tmp_path: Path):
    report = tmp_path / "subtests.xml"
    header = 'name="pytest" errors="0" failures="0" skipped="0"'
    report.write_text(
        f'<testsuites name="pytest tests"><testsuite {header} tests="17">'
        f"{_make_cases(14)}</testsuite></testsuites>",
        encoding="utf-8",
    )
    summary, findings = evaluate_junit_xml(report, min_tests=14)
    assert summary.tests == 14
    assert findings == []
    _, below_floor = evaluate_junit_xml(report, min_tests=15)
    assert "junit-test-count-drop" in {f.rule for f in below_floor}

    understated = tmp_path / "understated.xml"
    understated.write_text(
        f'<testsuite {header} tests="13">{_make_cases(14)}</testsuite>', encoding="utf-8"
    )
    assert "junit-inconsistent-counts" in {f.rule for f in evaluate_junit_xml(understated)[1]}


def test_suite_result_skip(tmp_path):
    report = tmp_path / "result.xml"
    report.write_text(
        '<testsuite status="passed" result="skipped"><testcase name="x"/></testsuite>'
    )
    assert "junit-skipped-tests" in {v.rule for v in evaluate_junit_xml(report)[1]}


def test_two_failure_children_one_named_test(tmp_path):
    report = tmp_path / "subtests.xml"
    report.write_text(
        '<testsuite failures="2" tests="3"><testcase name="x">'
        "<failure/><failure/></testcase></testsuite>"
    )
    summary, findings = evaluate_junit_xml(report)
    assert (summary.tests, summary.failures) == (1, 2)
    assert [f.rule for f in findings] == ["junit-test-failures"]
