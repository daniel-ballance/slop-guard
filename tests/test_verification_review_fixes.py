"""Negative fixtures from review: approval can add to a run but never lower what the base asks."""

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from slop_guard.approval import ApproveStreams, run_approve
from slop_guard.cli import main
from slop_guard.config import load_config
from slop_guard.doctor import uncovered_roots
from slop_guard.verification.verdict import UNKNOWN, approval_notes

RUNNER = """
import os
import sys
from pathlib import Path

out = Path(os.environ["SLOP_GUARD_EVIDENCE"])
cases = "".join(f'<testcase name="{name}"/>' for name in sys.argv[1:])
out.joinpath("junit.xml").write_text(f"<testsuite>{cases}</testsuite>")
out.joinpath("checks.xml").write_text('<testsuite><testcase name="live"/></testsuite>')
sources = [str(p) for p in sorted(Path("src").rglob("*.py"))]
out.joinpath("coverage.info").write_text(
    "".join(f"SF:{name}\\nDA:1,1\\nBRDA:1,0,0,1\\nend_of_record\\n" for name in sources)
)
out.joinpath("regressions.json").write_text('{"base_sha": "none", "failures": {}}')
extra = Path("after_run.py")
if extra.is_file():
    exec(extra.read_text())
"""
HEAD = """
[python]
source_roots = ["src"]
[python.verification]
runner = [{exe}, "exercise.py", "filter", "shared_case"]
min_tests = 2
mutation_score = 0.9
"""
TRANSPORT = """
[[python.verification.areas]]
id = "transport"
paths = ["src/http"]
tests = ["filter"]
checks = ["live"]
gates = ["branches"]
needs = ["shared"]
regressions = { filter = "expected one" }
profile_checks = { ios = ["old"] }
"""
SHARED = """
[[python.verification.areas]]
id = "shared"
paths = ["src/shared"]
tests = ["shared_case"]
"""
BASE = HEAD.format(exe=json.dumps(sys.executable)) + TRANSPORT + SHARED
KEPT = ("tests", "checks", "gates", "regressions", "runner", "min_tests", "mutation_score")


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", ".")
    _git(root, "commit", "-m", message)


def _approve(root: Path) -> None:
    out = io.StringIO()
    streams = ApproveStreams(
        is_tty=lambda: True, prompt=lambda _: "approve", stdout=out, stderr=out
    )
    assert run_approve(root, "main", io=streams) == 0
    _commit(root, "approval")


def _run(capsys, root: Path, command: str, code: int, *args: str) -> dict:
    capsys.readouterr()
    assert main([command, str(root), "--base", "main", "--json", *args]) == code
    return json.loads(capsys.readouterr().out)


def _project(tmp_path: Path, policy: str = BASE, *, nested: bool = False) -> Path:
    top = tmp_path / "repo"
    root = top / "sub" if nested else top
    for name in ("src/http", "src/shared"):
        (root / name).mkdir(parents=True)
    (root / "slop-guard.toml").write_text(policy)
    (root / "exercise.py").write_text(RUNNER)
    (root / ".gitignore").write_text("after_run.py\n")
    (root / "src/http/h.py").write_text("X = 1\n")
    (root / "src/shared/s.py").write_text("S = 1\n")
    if nested:
        (top / ".github").mkdir()
        (top / ".github/a").write_text("orig\n")
    _git(top, "init", "-b", "main")
    _git(top, "config", "user.name", "Test")
    _git(top, "config", "user.email", "test@example.org")
    _commit(top, "base")
    _git(top, "checkout", "-b", "feature")
    return root


def test_approved_weakening_and_new_areas_leave_the_base_plan_untouched(tmp_path: Path, capsys):
    root = _project(tmp_path)
    (root / "src/http/h.py").write_text("X = 2\n")
    reviewed = _run(capsys, root, "plan", 0)["plan"]
    weaker = (
        '[python]\nsource_roots = ["src"]\n[python.verification]\nrunner = ["true"]\n'
        "min_tests = 1\nmutation_score = 0.1\n"
        '[[python.verification.areas]]\nid = "renamed"\npaths = ["src/http"]\n'
        'regressions = { filter = "anything" }\n'
        '[[python.verification.areas]]\nid = "extra"\npaths = ["."]\ntests = ["leak"]\n'
        'checks = ["leak_check"]\ngates = ["mutation"]\n'
    )
    (root / "slop-guard.toml").write_text(weaker)
    (root / "src/new").mkdir()
    (root / "src/new/n.py").write_text("N = 1\n")
    _commit(root, "feature")
    _approve(root)
    plan = _run(capsys, root, "plan", 1)
    assert plan["config_changes_allowed"] == ["slop-guard.toml"]
    assert "approved_additions" not in plan
    assert {key: plan["plan"][key] for key in KEPT} == {key: reviewed[key] for key in KEPT}
    assert plan["plan"]["unmapped"] == ["src/new/n.py"]
    assert set(plan["plan"]["areas"]) == {"transport", "shared"}
    assert plan["classification"]["groups"][0]["new_areas"] == ["extra"]


def test_added_dot_path_selects_with_needs_but_never_classifies(tmp_path: Path, capsys):
    root = _project(tmp_path)
    edited = TRANSPORT.replace('paths = ["src/http"]', 'paths = ["src/http", ".", "."]').replace(
        'tests = ["filter"]', 'tests = ["filter", "more", "more"]'
    )
    edited = edited.replace('filter = "expected one"', 'filter = "reworded", later = "new one"')
    edited = edited.replace('ios = ["old"]', 'ios = ["old", "new"]')
    (root / "slop-guard.toml").write_text(
        HEAD.format(exe=json.dumps(sys.executable)) + edited + SHARED
    )
    (root / "src/new").mkdir()
    (root / "src/new/n.py").write_text("N = 1\n")
    _commit(root, "feature")
    _approve(root)
    plan = _run(capsys, root, "plan", 1)
    assert plan["approved_additions"] == {
        "transport": {
            "paths": ["."],
            "tests": ["more"],
            "regressions": [["later", "new one"]],
        }
    }
    assert plan["plan"]["unmapped"] == ["src/new/n.py"]
    assert plan["plan"]["areas"]["shared"] == ["required by transport"]
    assert plan["plan"]["regressions"] == [["filter", "expected one"], ["later", "new one"]]
    assert plan["plan"]["checks"] == ["live"]
    assert plan["plan"]["gates"] == ["branches"]
    capsys.readouterr()
    assert main(["plan", str(root), "--base", "main"]) == 1
    assert "approved addition  transport  regressions  later: new one" in capsys.readouterr().out
    profile = _run(capsys, root, "plan", 1, "--profile", "ios")
    assert (profile["plan"]["tests"], profile["plan"]["checks"]) == ([], ["old"])
    blocked = _run(capsys, root, "verify", 1, "--profile", "ios")
    assert "Skipped the runner" in str(blocked["missing"])


def test_skip_notice_only_when_a_runner_would_have_run(tmp_path: Path, capsys):
    root = _project(tmp_path)
    (root / "src/new").mkdir()
    (root / "src/new/theme.css").write_text("body { color: red; }\n")
    for extra in ((), ("--collect-incomplete",)):
        styled = _run(capsys, root, "verify", 1, *extra)
        assert styled["plan"]["unmapped"] == ["src/new/theme.css"]
        assert "Skipped the runner" not in str(styled["missing"])
        assert "receipt" not in styled

    lines = [line for line in BASE.splitlines() if not line.startswith("runner =")]
    bare = _project(tmp_path / "bare", "\n".join(lines))
    (bare / "src/new").mkdir()
    (bare / "src/new/n.py").write_text("N = 1\n")
    unconfigured = _run(capsys, bare, "verify", 1)
    assert "Configure verification.runner" in str(unconfigured["missing"])
    assert "Skipped the runner" not in str(unconfigured["missing"])


def test_runner_edit_to_an_approved_file_outside_the_project_fails_verify(tmp_path: Path, capsys):
    root = _project(tmp_path, nested=True)
    (root / "src/http/h.py").write_text("X = 2\n")
    (root.parent / ".github/a").write_text("reviewed edit\n")
    _commit(root.parent, "feature")
    _approve(root)
    assert _run(capsys, root, "plan", 0)["config_changes_allowed"] == ["../.github/a"]
    (root / "after_run.py").write_text('Path("../.github/a").write_text("after approval\\n")\n')
    failed = _run(capsys, root, "verify", 1)
    assert "Candidate changed during verification. Rerun verify." in failed["missing"]


def test_receipt_from_before_an_approved_addition_is_stale(tmp_path: Path, capsys):
    root = _project(tmp_path)
    (root / "src/shared/s.py").write_text("S = 2\n")
    _commit(root, "feature")
    assert _run(capsys, root, "verify", 0)["plan"]["tests"] == ["shared_case"]
    added = SHARED.replace('tests = ["shared_case"]', 'tests = ["shared_case", "filter"]')
    (root / "slop-guard.toml").write_text(
        HEAD.format(exe=json.dumps(sys.executable)) + TRANSPORT + added
    )
    _commit(root, "policy")
    _approve(root)
    stale = _run(capsys, root, "evidence", 1)
    assert stale["plan"]["tests"] == ["filter", "shared_case"]
    assert "Stale evidence" in str(stale["missing"])


def test_stale_approval_names_the_file_the_base_changed(tmp_path: Path, capsys):
    root = _project(tmp_path)
    added = SHARED.replace('tests = ["shared_case"]', 'tests = ["shared_case", "filter"]')
    (root / "slop-guard.toml").write_text(
        HEAD.format(exe=json.dumps(sys.executable)) + TRANSPORT + added
    )
    _commit(root, "feature")
    _approve(root)
    assert _run(capsys, root, "plan", 0)["violations"] == []
    _git(root, "checkout", "main")
    (root / "slop-guard.toml").write_text(BASE.replace("min_tests = 2", "min_tests = 3"))
    _commit(root, "base moves")
    _git(root, "checkout", "feature")
    stale = _run(capsys, root, "plan", 1)
    record = [v for v in stale["violations"] if v["path"] == "slop-guard.approval"]
    assert "The base changed slop-guard.toml since this branch diverged." in record[0]["message"]


def test_preview_survives_a_bad_base_version_pin_and_admits_when_it_cannot_tell(tmp_path: Path):
    root = _project(tmp_path, BASE.replace("[python]", '[python]\nrequired_version = "===bad"'))
    (root / "src/new").mkdir()
    (root / "src/new/n.py").write_text("N = 1\n")
    assert (
        "Owner classification needed for 1 file(s) under src/new" in approval_notes(root, "main")[0]
    )
    (root / "slop-guard.toml").write_text("[python\n")
    assert approval_notes(root, "main") == [UNKNOWN]
    assert approval_notes(root, "missing-ref") == []
    plain = _project(tmp_path / "plain", '[python]\nsource_roots = ["src"]\n')
    (plain / "src/new.py").write_text("N = 1\n")
    assert approval_notes(plain, "main") == []


def test_doctor_counts_areas_without_paths_and_review_rejects_bad_groups(tmp_path: Path, capsys):
    policy = '[python]\nsource_roots = ["src"]\n[[python.verification.areas]]\nid = "smoke"\n'
    root = _project(tmp_path, policy)
    assert uncovered_roots(load_config(root)) == ["src"]
    report = tmp_path / "report.json"
    for groups in ([{"bad": 1}], "text", [{"scope": 1, "status": "absent"}]):
        body = {"violations": [], "engine": "python", "classification": {"groups": groups}}
        report.write_text(json.dumps(body))
        capsys.readouterr()
        assert main(["review", str(report), "--json"]) == 2
        assert json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize("command", ["plan", "evidence"])
def test_collect_incomplete_belongs_to_verify_only(tmp_path: Path, command: str, capsys):
    root = _project(tmp_path)
    capsys.readouterr()
    assert main([command, str(root), "--base", "main", "--collect-incomplete", "--json"]) == 2
