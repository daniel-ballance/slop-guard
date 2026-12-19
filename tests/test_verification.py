"""End-to-end verification against a local project with a deterministic report producer."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from slop_guard.checks.source import SourceChecks
from slop_guard.cli import main
from slop_guard.config import parse_config_text
from slop_guard.git import GitTrustError
from slop_guard.verification.coverage import check_coverage
from slop_guard.verification.plan import git
from slop_guard.verification.review import render_review
from slop_guard.verification.verdict import render

RUNNER = """
import json
import os
from pathlib import Path

plan = json.loads(os.environ["SLOP_GUARD_PLAN"])
out = Path(os.environ["SLOP_GUARD_EVIDENCE"])
out.joinpath("junit.xml").write_text('<testsuite><testcase name="filter"/></testsuite>')
out.joinpath("checks.xml").write_text('<testsuite><testcase name="browser"/></testsuite>')
out.joinpath("coverage.info").write_text("SF:src/orders.py\\nDA:1,3\\nBRDA:1,0,0,1\\nend_of_record\\n")
out.joinpath("regressions.json").write_text(json.dumps({
    "base_sha":plan["base_sha"],
    "failures":{"filter":{"kind":"assertion","message":"expected one order"}},
}))
out.joinpath("mutation.txt").write_text("first: killed")
"""
POLICY = f"""
[python]
source_roots = ["src"]
[python.verification]
runner = [{json.dumps(sys.executable)}, "exercise.py"]
[[python.verification.areas]]
id="orders"
paths=["src/orders.py"]
gates=["branches","mutation"]
needs=["ui"]
regressions={{filter="expected one order"}}
[[python.verification.areas]]
id="ui"
checks=["browser"]
needs=["orders"]
"""


def _git(root: Path, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def project(tmp_path: Path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "slop-guard.toml").write_text(POLICY)
    (root / "exercise.py").write_text(RUNNER)
    (root / "src/orders.py").write_text("TOTAL = 1\n")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.org")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    (root / "src/orders.py").write_text("TOTAL = 2\n")
    return root


def _run(capsys, root, command, code=0, *args):
    status = main([command, str(root), "--base", "HEAD", "--json", *args])
    output = json.loads(capsys.readouterr().out)
    assert status == code, output
    return output


def test_verify_and_replay_exact_candidate(project, capsys):
    plan = _run(capsys, project, "plan")["plan"]
    assert plan["lines"] == {"src/orders.py": [[1, 1]]}
    assert plan["areas"]["ui"] == ["required by orders"]
    assert plan["tests"] == ["filter"]
    assert not list((project / ".git").glob("slop-guard*"))
    assert "Missing" in _run(capsys, project, "evidence", 1)["missing"][0]
    result = _run(capsys, project, "verify")
    assert result["observed"]["mutmut"]["score"] == 1
    assert result["observed"]["coverage"]["src/orders.py"]["measured"] == [1]
    assert set(result["report_sha256"]) == set(plan["reports"])
    assert _run(capsys, project, "evidence")["plan"] == plan
    (project / "src/orders.py").write_text("TOTAL = 3\n")
    assert "Stale" in _run(capsys, project, "evidence", 1)["missing"][0]


@pytest.mark.parametrize(
    ("before", "after", "issue"),
    [
        ("DA:1,3", "DA:1,0", "zero executions"),
        ("DA:1,3", "DA:2,1", "no LCOV"),
        ("BRDA:1,0,0,1", "BRDA:1,0,0,-", "untested decisions"),
        ('name="filter"', 'name="other"', "exactly one junit"),
        ('name="browser"', 'name="other"', "exactly one checks"),
        ('name="browser"/>', 'name="browser"><skipped/></testcase>', "browser"),
        ('"assertion"', '"infrastructure"', "must fail"),
        ('"expected one order"', '"unrelated"', "must fail"),
        ("first: killed", "first: survived", "score"),
        ("checks.xml", "missing.xml", "Missing checks.xml"),
    ],
)
def test_insufficient_evidence(project, capsys, before, after, issue):
    (project / "exercise.py").write_text(RUNNER.replace(before, after))
    out = _run(capsys, project, "verify", 1)
    assert issue in str(out["missing"])


def test_failed_run_cannot_reuse_reports(project, capsys):
    _run(capsys, project, "verify")
    (project / "exercise.py").write_text("raise SystemExit(3)\n")
    result = _run(capsys, project, "verify", 1)
    assert "exit 3" in str(result["missing"])
    assert "Missing junit.xml" in str(result["missing"])
    assert _run(capsys, project, "evidence", 1)["report_sha256"] == {}


def test_candidate_cannot_drop_requirements_or_hide_rename(project, capsys):
    (project / "slop-guard.toml").write_text("[python]\n")
    (project / "src/orders.py").rename(project / "src/new.py")
    result = _run(capsys, project, "plan", 1)
    assert "src/orders.py" in result["plan"]["changed"]
    assert result["plan"]["lines"] == {"src/new.py": [[1, 1]]}
    assert result["plan"]["unmapped"] == ["src/new.py"]
    assert result["plan"]["tests"] == ["filter"]
    assert result["violations"][0]["actor"] == "owner"


def test_docs_only_and_json_errors(project, capsys):
    (project / "src/orders.py").write_text("TOTAL = 1\n")
    (project / "notice.md").write_text("Read me")
    result = _run(capsys, project, "verify")
    assert result["plan"]["reports"] == []
    assert "receipt" not in result
    for args in (["plan"], ["check", str(project), "--base", "absent"], ["check", "--unknown"]):
        assert main([*args, "--json"]) == 2
        error = json.loads(capsys.readouterr().out)
        assert error["error"]
        assert error["hint"]
        assert error["error_code"] == ("unresolved_base" if "absent" in args else "invalid_input")


@pytest.mark.parametrize(
    "invalid",
    [
        'runner="python"',
        'runner=[""]',
        "unknown=1",
        'areas="not a list"',
        'areas=[{id="x", paths=["../src"]}]',
        'areas=[{id="x", needs=["missing"]}]',
        'areas=[{id="x", gates=["optional"]}]',
        'areas=[{id="x"},{id="x"}]',
        "min_tests=0",
        "mutation_score=nan",
    ],
)
def test_invalid_policy(invalid):
    with pytest.raises((TypeError, ValueError)):
        parse_config_text(None, slop_guard_toml_text="[python.verification]\n" + invalid)


@pytest.mark.parametrize("raw", ["DA:1,-1", "DA:1,2\nDA:1,3", "BRDA:1,1,2,x", "DA:1,NaN"])
def test_bad_counts(project, raw):
    with pytest.raises(ValueError, match=r"LCOV|repeated"):
        check_coverage(
            project,
            f"SF:src/orders.py\n{raw}\nend_of_record",
            {"src/orders.py": [[1, 1]]},
            branches=False,
        )


def test_init_preview_and_directives(tmp_path, capsys):
    script = tmp_path / "main.py"
    script.write_text("VALUE = 1  # Partner rounds per item\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python=">=3.14"\n')
    args = ["init", str(tmp_path), "--github", "--profile", "integrity"]
    assert main([*args, "--json", "--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert 'python-version: "3.14"' in preview["actions"][1]["content"]
    assert main(args) == 0
    for action in preview["actions"]:
        assert (tmp_path / action["path"]).read_text().endswith(action["content"])
    assert main(["check", str(tmp_path)]) == 0
    script.write_text("VALUE = 1  # type: ignore\n")
    assert main(["check", str(tmp_path)]) == 1


def test_growth_and_target_only_drift(project, capsys):
    (project / "slop-guard.toml").write_text("[python]\nmax_file_loc=1")
    (project / "src/orders.py").write_text("X=1\nY=2\n")
    _git(project, "commit", "-am", "legacy")
    _git(project, "branch", "topic")
    (project / "slop-guard.toml").write_text("[python]\nmax_file_loc=1\nmax_function_loc=5")
    _git(project, "commit", "-am", "upstream")
    _git(project, "switch", "topic")
    (project / "src/orders.py").write_text("X=1\nY=2\nZ=3\n")
    assert main(["check", str(project), "--base", "main", "--json"]) == 1
    changes = json.loads(capsys.readouterr().out)["violations"]
    assert changes[0]["reason"] == "upstream_only"
    assert changes[0]["actor"] == "author"
    metric = changes[1]
    assert metric["fails_check"]
    assert not metric["blocking"]
    assert (metric["previous"], metric["ceiling"], metric["target"], metric["delta"]) == (
        2,
        2,
        1,
        1,
    )


def test_partial_instrumentation_and_report_edits(project, capsys):
    (project / "src/orders.py").write_text("X = 3\nY = 4\n")
    result = _run(capsys, project, "verify", 1)
    assert "no LCOV counters" in str(result["missing"])
    path = Path(result["receipt"])
    data = json.loads(path.read_bytes())
    data["reports"]["coverage.info"] = "SF:src/orders.py\nDA:1,5\nDA:2,6\nend_of_record\n"
    path.write_text(json.dumps(data))
    assert "digest mismatch" in str(_run(capsys, project, "evidence", 1)["missing"])


def test_full_replay_and_ci_attempt_binding(project, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "100")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    (project / "src/orders.py").write_text("TOTAL = 1\n")
    file = project.parent / "receipt.json"
    args = ["--full", "--receipt", str(file)]
    result = _run(capsys, project, "verify", 0, *args)
    assert result["plan"]["full"]
    assert _run(capsys, project, "evidence", 0, *args)["observed"]["junit"]["cases"] == ["filter"]
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    assert "another CI" in str(_run(capsys, project, "evidence", 1, *args)["missing"])


def test_consolidated_owner_handoff(tmp_path, capsys):
    paths = []
    for engine in ("python", "ts"):
        report = tmp_path / f"{engine}.json"
        report.write_text(
            json.dumps(
                {
                    "engine": engine,
                    "project": engine,
                    "violations": [
                        {
                            "rule": "protected-config-modified",
                            "path": "../.github/ci.yml",
                            "change": "added",
                        },
                        {
                            "rule": "protected-config-modified",
                            "path": "lock",
                            "reason": "upstream_only",
                        },
                        {"rule": "max-file-loc", "path": "other"},
                    ],
                }
            )
        )
        paths.append(str(report))
    assert main(["review", *paths, "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["paths"]
    assert len(rows) == 3
    assert rows[0]["engines"] == ["python (python)", "ts (ts)"]
    assert rows[1]["action"] == "sync"
    assert main(["review", *paths]) == 0
    assert capsys.readouterr().out.count(".github/ci.yml") == 1


def test_runner_mutating_candidate_invalidates_receipt(project, capsys):
    (project / "exercise.py").write_text(RUNNER + '\nPath("src/orders.py").write_text("Y = 8")\n')
    assert "Candidate changed" in str(_run(capsys, project, "verify", 1)["missing"])


def test_project_relative_gate_names_skips(project, capsys):
    (project / "junit.xml").write_text(
        '<testsuite><testcase name="good"/><testcase name="slow"><skipped/></testcase></testsuite>'
    )
    assert main(["check", str(project), "--json", "--junit", "junit.xml"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert "slow" in payload["violations"][0]["message"]
    assert payload["gates"]["junit"]["executed"] == 1


def test_invalid_proposal_goes_to_author(project, capsys):
    (project / "slop-guard.toml").write_text("[python]\nunknown_key = true")
    finding = _run(capsys, project, "check", 1)["violations"][0]
    assert finding["actor"] == "author"
    assert finding["reason"] == "invalid_proposal"
    assert "unknown_key" in finding["message"]


@pytest.mark.parametrize("status", ['disabled="true"', 'outcome="pending"', 'result="cancelled"'])
def test_nonpassing_named_cases_never_satisfy_criteria(project, capsys, status):
    (project / "exercise.py").write_text(RUNNER.replace('name="filter"', f'name="filter" {status}'))
    assert "filter" in str(_run(capsys, project, "verify", 1)["missing"])


def test_same_protected_file_separates_verification_from_static_settings(project, capsys):
    content = '[tool.slop-guard]\n[tool.slop-guard-verification]\nrunner = ["pytest"]'
    assert parse_config_text(content).verification.runner == ("pytest",)
    with pytest.raises(ValueError, match="Duplicate verification"):
        parse_config_text(content + "\n[tool.slop-guard.verification]")
    with pytest.raises(ValueError, match="static policy"):
        parse_config_text("[tool.slop-guard-verification]")
    policy = POLICY.replace("python.verification", "python-verification")
    assert parse_config_text(None, slop_guard_toml_text=policy).verification.areas[0].id == "orders"
    assert "exactly one" in _run(capsys, project, "plan", 2, "--base", "HEAD")["error"]


def test_multiline_statement_uses_enclosing_counter_and_preserves_misses(project):
    (project / "src/orders.py").write_text("TOTAL = sum([\n  2,\n  3,\n])\n")
    report = "SF:src/orders.py\nDA:1,1\nend_of_record"
    spans = {"src/orders.py": [[2, 2]]}
    issues, summary = check_coverage(project, report, spans, branches=False)
    assert not issues
    file = summary["src/orders.py"]
    assert isinstance(file, dict)
    assert file["statement_lines"] == [1]
    issues, _ = check_coverage(project, report.replace("1,1", "1,0"), spans, branches=True)
    assert "zero executions" in issues[0]
    assert "no branch data" in issues[1]


@pytest.mark.parametrize(
    "data",
    [
        "SF:src/orders.py",
        "end_of_record",
        "SF:absent",
        "SF:src/orders.py\nBRDA:1,,0,1\nend_of_record",
    ],
)
def test_rejects_incomplete_coverage(project, data):
    with pytest.raises(ValueError, match=r"LCOV|BRDA"):
        check_coverage(project, data, {"src/orders.py": [[1, 1]]}, branches=True)


def test_unsafe_receipt_destinations_preserve_user_data(project, capsys):
    path = project / ".git" / "user.json"
    path.write_text("{}")
    link = path.with_suffix(".link")
    link.symlink_to(path)
    for item in [path, link]:
        assert "error" in _run(capsys, project, "verify", 2, "--receipt", str(item))
    assert path.read_text() == "{}"
    (project / "exercise.py").write_text(
        RUNNER + f"\nPath({str(link)!r}).symlink_to({str(path)!r})"
    )
    link.unlink()
    assert "destination" in _run(capsys, project, "verify", 2, "--receipt", str(link))["error"]
    assert path.read_text() == "{}"


def test_verification_text_reports_omissions_and_activity(project, capsys):
    def show(command, status=0):
        assert main([command, str(project), "--base", "HEAD"]) == status
        return capsys.readouterr().out

    assert "PLANNED" in show("plan")
    assert "FAIL" in show("evidence", 1)
    assert "junit  1 executed" in show("verify")
    assert "coverage  src/orders.py  1-1" in show("evidence")
    (project / "src/orders.py").write_text("TOTAL = 1\n")
    static = show("plan")
    assert "Static checks only" in static
    assert "No matching change" in static
    (project / "slop-guard.toml").write_text("[python]\n")
    assert "slop-guard.toml" in show("plan", 1)
    _git(project, "commit", "-am", "static only")
    (project / "src/orders.py").write_text("TOTAL = 0\n")
    assert "verification.runner" in show("plan", 1)


def test_invalid_evidence_shape_and_base(project, capsys):
    for script, expected in [
        (RUNNER.replace('plan["base_sha"]', '"wrong"'), "merge base"),
        (RUNNER.replace('"failures":', '"irrelevant":'), "Missing base"),
        (RUNNER.replace("DA:1,3", "DA:1,-2"), "Invalid verification report"),
    ]:
        (project / "exercise.py").write_text(script)
        assert expected in str(_run(capsys, project, "verify", 1)["missing"])


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"violations": []},
        {"engine": "ts", "violations": [{"rule": "protected-config-modified"}]},
    ],
)
def test_incomplete_review_input_is_an_error(tmp_path, capsys, payload):
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payload))
    assert main(["review", str(path), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "invalid_input"


def test_conflicting_interpreters_need_an_explicit_decision(tmp_path, capsys):
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python="<3.12"\n')
    assert main(["init", str(tmp_path), "--dry-run", "--github", "--json"]) == 2
    assert "--python-version" in json.loads(capsys.readouterr().out)["error"]


def test_plan_requires_conformance_and_tracks_link_changes(project, capsys):
    (project / "slop-guard.toml").write_text(POLICY.replace('"mutation"', '"conformance"'))
    _git(project, "add", "slop-guard.toml")
    _git(project, "commit", "-m", "require model replay")
    link = project / "src/link.py"
    link.symlink_to("orders.py")
    result = _run(capsys, project, "plan", 1)
    assert "conformance.json" in result["plan"]["reports"]
    assert "src/link.py" in result["plan"]["changed"]
    assert "src/link.py" not in result["plan"]["lines"]
    assert any("symlink" in item["rule"] for item in result["violations"])


def test_human_gate_summary_and_explanation(project, capsys):
    assert main(["explain", "--json"]) == 0
    assert "no-hash-comments" in json.loads(capsys.readouterr().out)
    (project / "report.xml").write_text(
        '<testsuite><testcase name="slow"><skipped/></testcase></testsuite>'
    )
    (project / "src/orders.py").write_text("X = 2  # banned\n")
    assert main(["check", str(project), "--base", "HEAD", "--junit", "report.xml"]) == 1
    output = capsys.readouterr().out
    assert "Gates evaluated" in output
    assert "Policy base" in output
    assert "slow" in output


def test_validation_requires_git_and_initialized_context(tmp_path):
    with pytest.raises(GitTrustError):
        git(tmp_path, "rev-parse", "--verify", "HEAD")
    with pytest.raises(RuntimeError, match="module graph"):
        SourceChecks().evaluate("orders.py", ("", ast.parse("")), has_lock=False, locked={})
    with pytest.raises(TypeError):
        render({"plan": None})
    with pytest.raises(TypeError):
        render_review({"paths": None})


def test_test_size_growth_includes_the_original_limit(project, capsys):
    (project / "slop-guard.toml").write_text('[python]\nmax_test_file_loc=1\ntest_roots=["tests"]')
    (project / "tests").mkdir()
    test_file = project / "tests/test_example.py"
    test_file.write_text("def test_example():\n    assert True\n")
    _git(project, "add", "slop-guard.toml", "tests")
    _git(project, "commit", "-m", "test baseline")
    test_file.write_text("def test_example():\n    actual = 2 + 2\n    assert actual == 4\n")
    rows = _run(capsys, project, "check", 1)["violations"]
    size = next(row for row in rows if row["rule"] == "max-test-file-loc")
    assert (size["previous"], size["target"], size["delta"]) == (2, 1, 1)
