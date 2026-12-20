"""Classification stays with the base policy while approved additions tighten the same run."""

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from slop_guard.approval import ApproveStreams, run_approve
from slop_guard.cli import main
from slop_guard.verification.review import render_review, review

RUNNER = """
import os
import sys
from pathlib import Path

Path("ran.marker").write_text("x")
out = Path(os.environ["SLOP_GUARD_EVIDENCE"])
cases = "".join(f'<testcase name="{name}"/>' for name in sys.argv[1:])
out.joinpath("junit.xml").write_text(f"<testsuite>{cases}</testsuite>")
out.joinpath("checks.xml").write_text('<testsuite><testcase name="live"/></testsuite>')
sources = [name for name in ("src/http/h.py", "src/acp/a.py") if Path(name).is_file()]
out.joinpath("coverage.info").write_text(
    "".join(f"SF:{name}\\nDA:1,1\\nBRDA:1,0,0,1\\nend_of_record\\n" for name in sources)
)
"""


def _policy(body: str, cases: str = '"filter"') -> str:
    return f"""
[python]
source_roots = ["src"]
[python.verification]
runner = [{json.dumps(sys.executable)}, "exercise.py", {cases}]
[[python.verification.areas]]
id = "transport"
{body}
"""


BASE = 'paths = ["src/http"]\ntests = ["filter"]'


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


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "src/http").mkdir(parents=True)
    (root / "slop-guard.toml").write_text(_policy(BASE))
    (root / "exercise.py").write_text(RUNNER)
    (root / ".gitignore").write_text("ran.marker\n.slop-guard/\n")
    (root / "src/http/h.py").write_text("X = 1\n")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.org")
    _commit(root, "base")
    _git(root, "checkout", "-b", "feature")
    return root


def _add_acp(root: Path, policy: str) -> None:
    (root / "src/acp").mkdir()
    (root / "src/acp/a.py").write_text("Y = 1\n")
    (root / "slop-guard.toml").write_text(policy)
    _commit(root, "feature")


def test_approved_candidate_mapping_cannot_classify_its_own_files(project: Path, capsys):
    _add_acp(project, _policy('paths = ["src/acp", "src/http"]\ntests = ["filter"]'))
    assert main(["approve", str(project), "--base", "main"]) == 2
    preview = capsys.readouterr().out
    assert "Owner classification needed for 1 file(s) under src/acp" in preview
    assert "Approving this diff does not classify these files." in preview
    _approve(project)

    for extra in ((), ("--full",)):
        plan = _run(capsys, project, "plan", 1, *extra)
        assert plan["config_changes_allowed"] == ["slop-guard.toml"]
        assert plan["approved_additions"] == {"transport": {"paths": ["src/acp"]}}
        assert plan["plan"]["areas"]["transport"] == ["src/acp/a.py"]
        assert plan["plan"]["unmapped"] == ["src/acp/a.py"]
        assert plan["classification"]["groups"] == [
            {
                "scope": "src/acp",
                "status": "candidate_only",
                "files": ["src/acp/a.py"],
                "candidate_areas": ["transport"],
                "new_areas": [],
            }
        ]
        assert plan["classification"]["policy_sha"] == plan["plan"]["policy_sha"]
        assert "The candidate maps them to transport" in plan["missing"][0]

    blocked = _run(capsys, project, "verify", 1)
    assert "Skipped the runner" in blocked["missing"][-1]
    assert "receipt" not in blocked
    assert not (project / "ran.marker").exists()
    collected = _run(capsys, project, "verify", 1, "--collect-incomplete")
    assert (project / "ran.marker").exists()
    assert collected["observed"]["junit"]["cases"] == ["filter"]
    assert "Skipped the runner" not in str(collected["missing"])

    report = project / "plan.json"
    report.write_text(json.dumps(plan))
    handoff = render_review(review([str(report)]))
    assert "classify  candidate_only  src/acp  ·  python (.)" in handoff
    assert "Map unclassified paths in the base policy" in handoff


def test_unmapped_file_without_any_proposal_reports_absent_mapping(project: Path, capsys):
    (project / "src/acp").mkdir()
    (project / "src/acp/a.py").write_text("Y = 1\n")
    (project / "src/top.py").write_text("Z = 1\n")
    plan = _run(capsys, project, "plan", 1)
    groups = plan["classification"]["groups"]
    assert [(g["scope"], g["status"], g["new_areas"]) for g in groups] == [
        ("src", "absent", []),
        ("src/acp", "absent", []),
    ]
    assert "The candidate maps" not in str(plan["missing"])
    (project / "slop-guard.toml").write_text(_policy(BASE) + "unknown_key = 1\n")
    broken = _run(capsys, project, "plan", 1)
    assert [g["status"] for g in broken["classification"]["groups"]] == ["absent", "absent"]
    (project / "slop-guard.toml").write_text(_policy(BASE))
    assert main(["approve", str(project), "--base", "main"]) == 0
    assert "Owner classification needed" in capsys.readouterr().out


def test_new_candidate_area_is_reported_and_never_selected(project: Path, capsys):
    hollow = '\n[[python.verification.areas]]\nid = "hollow"\npaths = ["src/acp"]\n'
    _add_acp(project, _policy(BASE) + hollow)
    _approve(project)
    plan = _run(capsys, project, "plan", 1)
    assert plan["classification"]["groups"][0]["new_areas"] == ["hollow"]
    assert plan["plan"]["unmapped"] == ["src/acp/a.py"]
    assert "hollow" not in plan["plan"]["areas"]
    assert "approved_additions" not in plan


def test_approved_additions_apply_now_and_nothing_else_does(project: Path, capsys):
    candidate = (
        'paths = ["src/acp"]\ntests = ["new_acp"]\nchecks = ["live"]\n'
        'gates = ["branches"]\nregressions = { new_acp = "expected one" }'
    )
    (project / "src/http/h.py").write_text("X = 2\n")
    (project / "slop-guard.toml").write_text(_policy(candidate, '"new_acp"'))
    _commit(project, "feature")

    unapproved = _run(capsys, project, "plan", 1)
    assert unapproved["plan"]["tests"] == ["filter"]
    assert "approved_additions" not in unapproved

    _approve(project)
    plan = _run(capsys, project, "plan", 0)
    assert plan["verification_policy_source"] == "base+approved_additions"
    assert plan["approved_additions"] == {
        "transport": {
            "paths": ["src/acp"],
            "tests": ["new_acp"],
            "checks": ["live"],
            "gates": ["branches"],
            "regressions": [["new_acp", "expected one"]],
        }
    }
    assert plan["plan"]["tests"] == ["filter", "new_acp"]
    assert plan["plan"]["checks"] == ["live"]
    assert plan["plan"]["gates"] == ["branches"]
    assert plan["plan"]["runner"] == [sys.executable, "exercise.py", "filter"]
    assert plan["plan"]["areas"] == {"transport": ["src/http/h.py"]}

    capsys.readouterr()
    assert main(["plan", str(project), "--base", "main"]) == 0
    assert "approved addition  transport  tests  new_acp" in capsys.readouterr().out

    failed = _run(capsys, project, "verify", 1)
    assert "Expected exactly one junit case named 'new_acp'." in failed["missing"]
    assert "Missing regressions.json" in str(failed["missing"])


def test_added_test_passes_once_the_base_runner_reports_it(project: Path, capsys):
    (project / "slop-guard.toml").write_text(_policy(BASE, '"filter", "new_acp"'))
    _commit(project, "runner reports both cases")
    _git(project, "branch", "-f", "main", "HEAD")
    (project / "src/http/h.py").write_text("X = 2\n")
    added = 'paths = ["src/http"]\ntests = ["filter", "new_acp"]'
    (project / "slop-guard.toml").write_text(_policy(added, '"filter", "new_acp"'))
    _commit(project, "feature")
    _approve(project)
    passed = _run(capsys, project, "verify", 0)
    assert passed["plan"]["tests"] == ["filter", "new_acp"]
    assert passed["observed"]["junit"]["cases"] == ["filter", "new_acp"]
    assert _run(capsys, project, "evidence", 0)["ok"] is True


def test_pyproject_verification_table_is_policy_without_protect_configs(tmp_path: Path, capsys):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src/a.py").write_text("X = 1\n")
    table = '[tool.slop-guard]\nsource_roots = ["src"]\n[tool.slop-guard-verification]\n'
    (root / "pyproject.toml").write_text(table + "min_tests = 5\n")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.org")
    _commit(root, "base")
    (root / "pyproject.toml").write_text(table + "min_tests = 1\n")
    capsys.readouterr()
    assert main(["check", str(root), "--base", "HEAD", "--json"]) == 1
    violations = json.loads(capsys.readouterr().out)["violations"]
    assert [(v["rule"], v["path"]) for v in violations] == [
        ("protected-config-modified", "pyproject.toml")
    ]
