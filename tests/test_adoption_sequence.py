"""Run full adoption on temporary Git candidates, including uncommitted changes."""

import json
import shutil
import subprocess
import sys
import tomllib

import pytest
from adoption_fixtures import justify

from slop_guard.adoption import adapter, provision, replay, sequence
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.cli import main
from slop_guard.adoption.coverage_migrate import includes_tasks
from slop_guard.adoption.engines import Reports
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.progress import EXTERNAL
from slop_guard.adoption.sequence import Sequence, floors, guidance, result
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Changes, Options
from slop_guard.git import GitTrustError, rev_parse_commit


def _call(capsys, root, command, *args, expected=1):
    code = main([command, str(root), "--base", "main", "--json", *args])
    data = json.loads(capsys.readouterr().out)
    assert code == expected, data
    return data


def _repo(tmp_path):
    root = tmp_path / "post box"
    (root / "src").mkdir(parents=True)
    (root / "src/prices.py").write_text("RATE = 12\n")
    (root / ".gitignore").write_text(".venv/\n")
    (root / "pyproject.toml").write_text(
        '[project]\nname="post"\nversion="0"\nrequires-python=">=3.12"\n'
    )
    subprocess.run(["uv", "lock", "--offline"], cwd=root, check=True)
    replay._git(root, "init", "-b", "main")
    replay._git(root, "add", ".")
    replay._git(
        root, "-c", "user.name=Tester", "-c", "user.email=test@example.org", "commit", "-m", "base"
    )
    return root


def _configure(root):
    folder = root / "verification"
    folder.mkdir()
    script = """from pathlib import Path
import os
d = Path(os.environ["SLOP_GUARD_EVIDENCE"])
(d / "coverage.info").write_text("SF:src/prices.py\\nDA:1,1\\nend_of_record\\n")
(d / "junit.xml").write_text(
    '<testsuite tests="2"><testcase name="a" time="0.25"/><testcase name="b"/></testsuite>'
)
"""
    (folder / "cases").write_text(script)
    suite = json.dumps([sys.executable, "verification/cases"])
    (root / TASKS).write_text(f"[python]\nsuite = {suite}\n[python.checks]\n")
    (root / POLICY).write_text(
        f"[python-verification]\nrunner = {json.dumps(TASK_RUNNER)}\nmin_tests = 1\n"
        '[[python-verification.areas]]\nid = "base"\npaths = ["src"]\n'
        '[python]\nsource_roots=["src"]\n'
    )
    (root / ADAPTER).write_text(provision.launcher("runner"))


def test_resume_raises_floor_and_verifies_exact_candidate(tmp_path, capsys):
    root = _repo(tmp_path)
    _configure(root)
    evidence = tmp_path / "receipts"
    evidence.mkdir()
    args = ["--receipts", str(evidence), "--package", "domain"]
    preview = _call(capsys, root, "adopt", "--full", *args, "--plan", expected=0)
    assert preview["stage"] == "preview"
    assert not (root / "AGENTS.md").exists()
    assert not list(evidence.iterdir())
    assert "--package domain" in preview["resume"]
    (root / "untracked.txt").write_text("contents")
    (root / "staged.txt").write_text("contents")
    replay._git(root, "add", "staged.txt")
    response = _call(capsys, root, "adopt", "--full", *args)
    assert response["stage"] == "implement"
    assert response["milestones"] == [
        "provision",
        "check",
        "verify",
        "replay",
        "raise_floor",
        "check",
        "verify",
        "replay",
    ]
    assert response["reports"]["python"]["receipt"] == str(evidence / "python.json")
    cost = response["reports"]["python"]["performance"]
    assert cost["runner_seconds"] >= cost["phase_seconds"]["suite"] > 0
    assert cost["tests"] == {
        "executed": 2,
        "timed": 1,
        "summed_seconds": 0.25,
        "slowest": [{"case": "a", "seconds": 0.25}],
    }
    assert cost["history"]["previous_runs"] == 0
    assert response["next"]["id"] == "examples"
    assert response["adoption"]["replay_passed"]
    assert inspect_project(root).verification["python"].min_tests == 2
    again = _call(capsys, root, "resume", *args)
    assert again["actions"] == []
    assert again["reports"]["python"]["performance"]["history"]["previous_runs"] == 1
    assert again["next"] == response["next"]
    assert _call(capsys, root, "audit", *args, expected=0)["adoption"] == response["adoption"]
    (root / "untracked.txt").write_text("new contents")
    assert "Stale" in str(_call(capsys, root, "audit", *args)["reports"])


def test_resume_catches_missing_lcov_before_the_first_edit(tmp_path, capsys):
    root = _repo(tmp_path)
    _configure(root)
    cases = root / "verification/cases"
    cases.write_text(cases.read_text().replace("coverage.info", "unused.info"))
    failed = _call(capsys, root, "resume")
    assert failed["stage"] == "verify"
    assert "Missing coverage.info." in str(failed["reports"]["python"]["missing"])
    assert inspect_project(root).verification["python"].min_tests == 1


def test_resume_requires_and_rechecks_both_cases(tmp_path, capsys):
    root = _repo(tmp_path)
    _configure(root)
    directory = root / "verification/adoption"
    directory.mkdir()
    good = directory / "examples.py"
    bad = directory / "examples.negative.py"
    good.write_text("assert 1 + 1 == 2\n")
    bad.touch()
    preview = _call(capsys, root, "resume", "--plan", expected=0)
    assert "Provide both" in str(preview["warnings"])
    bad.write_text("raise AssertionError('negative case failed')\n")
    failed = _call(capsys, root, "resume")
    assert failed["stage"] == "verify"
    assert not failed["adoption"]["replay_passed"]
    assert inspect_project(root).verification["python"].min_tests == 1
    bad.write_text("assert int('-1') < 0\n")
    toy = _call(capsys, root, "resume")
    assert toy["stage"] == "verify"
    assert toy["reports"]["python"]["performance"]["failure"]["kind"] == "disconnected_negative"
    good.write_text("def total(a, b):\n    return a + b\n\n\nassert total(1, 1) == 2\n")
    bad.write_text(
        "import runpy\n"
        "total = runpy.run_path('verification/adoption/examples.py')['total']\n"
        "assert total(1, -2) < 0\n"
    )
    passed = _call(capsys, root, "resume")
    assert "challenge.scripts" in passed["reports"]["python"]["plan"]["checks"]
    assert passed["next"]["id"] == "properties"
    assert "examples" not in passed["adoption"]["pending"]
    assert "adoption.examples.negative" in passed["reports"]["python"]["plan"]["checks"]
    assert main(["resume", str(root), "--base", "main"]) == 1
    assert "verification/adoption/properties.negative.py" in capsys.readouterr().out
    bad.unlink()
    assert _call(capsys, root, "resume")["stage"] == "verify"


def test_python_pairs_cannot_shadow_stdlib_or_skip_assertions(tmp_path, capsys, monkeypatch):
    root = _repo(tmp_path)
    _configure(root)
    directory = root / "verification/adoption"
    directory.mkdir()
    (directory / "types.py").write_text(
        "from types import MappingProxyType\nassert MappingProxyType({}) == {}\n"
    )
    (directory / "types.negative.py").write_text(
        "import runpy\nfrom types import MappingProxyType\n"
        "proxy = runpy.run_path('verification/adoption/types.py')['MappingProxyType']\n"
        "assert proxy is MappingProxyType\n"
        "try:\n    proxy({})['bad'] = 0\n"
        "except TypeError:\n    pass\nelse:\n    raise AssertionError\n"
    )
    (directory / "examples.py").write_text("from enum import Enum\nassert Enum\n")
    negative = directory / "examples.negative.py"
    negative.write_text(
        "import runpy\n"
        "assert runpy.run_path('verification/adoption/examples.py')['Enum']\n"
        "assert int('-1') < 0\n"
    )
    failed = _call(capsys, root, "resume")
    assert failed["stage"] == "verify"
    assert "challenge.types" in failed["reports"]["python"]["plan"]["checks"]
    (directory / "types.py").write_text(
        "from types import MappingProxyType\nfrom pathlib import Path\n"
        "assert MappingProxyType({}) == {}\n"
        "import subprocess\n"
        f"subprocess.run([{shutil.which('ty')!r}, 'check', 'src'], check=True)\n"
    )
    response = _call(capsys, root, "resume")
    assert response["adoption"]["replay_passed"]
    assert not {"types", "examples"}.intersection(response["adoption"]["pending"])
    monkeypatch.setenv("PYTHONOPTIMIZE", "1")
    negative.write_text("assert False, 'the injected defect went undetected'\n")
    assert _call(capsys, root, "resume")["stage"] == "verify"


def test_refuses_unsafe_receipts_and_static_failures(tmp_path, capsys):
    root = _repo(tmp_path)
    _call(capsys, root, "adopt", "--receipts", str(tmp_path), expected=2)
    _call(capsys, root, "resume", "--receipts", str(root), expected=2)
    assert not (root / POLICY).exists()
    (root / "src/prices.py").write_text("not valid Python\n")
    failed = _call(capsys, root, "resume")
    assert failed["stage"] == "check"
    assert failed["milestones"] == ["provision"]
    assert "Fix the check" in str(guidance("check", "resume", None))


def test_replay_errors_cannot_mark_progress(tmp_path, capsys, monkeypatch):
    with pytest.raises(GitTrustError):
        replay.independent(inspect_project(tmp_path), "main", {})
    with pytest.raises(GitTrustError):
        replay._git(tmp_path, "rev-parse", "HEAD")
    root = _repo(tmp_path)
    project = inspect_project(root)
    (root / "package.json").write_text("{}")
    with pytest.raises(ValueError, match="selection changed"):
        replay.independent(project, rev_parse_commit(root, "HEAD"), {})
    (root / "package.json").unlink()
    _configure(root)
    monkeypatch.setattr(sequence, "independent", lambda *_: (1, {"python": {"ok": False}}))
    response = _call(capsys, root, "resume")
    assert response["stage"] == "replay"
    assert not response["adoption"]["replay_passed"]
    assert "raise_floor" not in response["milestones"]


def test_tools_and_task_preservation(tmp_path):
    (tmp_path / "pyproject.toml").write_text("""[dependency-groups]
dev=["ruff", "tach", "ty"]
""")
    (tmp_path / "tach.toml").touch()
    (tmp_path / "package.json").write_text(
        '{"devDependencies":{"typescript":"7","oxfmt":"1","oxlint":"1"}}'
    )
    (tmp_path / "tsconfig.json").write_text("{}")
    project = inspect_project(tmp_path)
    assert set(provision._tools(project, "python")) == {
        "adoption.format",
        "lint.ruff",
        "adoption.types",
        "adoption.boundaries",
        "boundaries.external",
    }
    assert set(provision._tools(project, "ts")) == {
        "adoption.format",
        "lint.oxlint",
        "adoption.types",
    }
    assert provision.pair("ts", "types")[0].endswith("types.ts")
    task = '[python]\nsuite=["a"]\n[python.checks]\n"adoption.format"=["custom"]\n'
    assert not includes_tasks(task, task.replace("custom", "other"))
    assert includes_tasks(task, task)
    warnings = []
    policy = f"[python-verification]\nrunner={json.dumps(TASK_RUNNER)}\n"
    _, updated = provision._extend(project, "python", policy, task, warnings)
    assert tomllib.loads(updated)["python"]["checks"]["adoption.format"] == ["custom"]
    assert "Preserved existing" in str(warnings)
    with pytest.raises(ValueError, match="Expected one"):
        provision._bind("", "python", {})
    with pytest.raises(ValueError, match="safely extend"):
        provision._bind('s="""[python.checks]\n"""\n[python."checks"]\n', "python", {"x": ["x"]})
    changes = Changes()
    provision.provision(project, changes)
    assert "custom runner" in str(changes.warnings)


@pytest.mark.parametrize("stage", ["external", "complete", "interfaces"])
def test_terminal_states_require_real_evidence(tmp_path, stage):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="parcel"\n' + ("[build-system]" if stage == "interfaces" else "")
    )
    project = inspect_project(tmp_path)
    checks = [
        "adoption." + str(r["id"])
        for r in assess(project, {})
        if stage != "external" or r["id"] not in EXTERNAL
    ]
    reports: Reports = {
        "python": {
            "ok": True,
            "plan": {"checks": checks, "tests": []},
            "observed": {"checks": {"cases": checks}, "junit": {"executed": 5}},
        }
    }
    workflow = Sequence(Options(), (), None, reports=reports, stage="verified")
    state, task = result(project, workflow)
    assert task is not None
    assert task["rationale_needed"]
    assert not task["checks"]
    assert not state["complete"]
    assert not state["local_complete"]
    justify(tmp_path)
    project = inspect_project(tmp_path)
    workflow.stage = "verified"
    state, task = result(project, workflow)
    assert workflow.stage == stage
    assert state["complete"] is (stage == "complete")
    assert state["local_complete"] is (stage in {"external", "complete"})
    assert not state["actionable"]
    assert guidance(stage, "guard resume", task)
    assert floors(project, reports) is None


def test_generated_tasks_extend_once_and_restore_missing_adapter(tmp_path, capsys):
    root = _repo(tmp_path)
    (root / "pyproject.toml").write_text(
        '[dependency-groups]\ndev=["pytest", "pytest-cov", "ruff"]'
    )
    first = _call(capsys, root, "adopt", "--full", "--plan", expected=0)
    for item in first["actions"]:
        path = root / item["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(item["content"])
    assert not _call(capsys, root, "resume", "--plan", expected=0)["actions"]
    (root / ADAPTER).unlink()
    repaired = _call(capsys, root, "resume", "--plan", expected=0)
    assert [edit["path"] for edit in repaired["actions"]] == [ADAPTER]


def test_full_adoption_proves_receipt_and_lock_rejections(tmp_path, capsys):
    root = _repo(tmp_path)
    _configure(root)
    first = _call(capsys, root, "resume")
    expected = {"evidence", "supply", "history", "duplication"}
    assert set(first["adoption"]["local_controls"]) == expected
    assert first["reports"]["python"]["receipt_probes"] == ["stale", "missing-junit"]
    assert "regressions.toml" in first["next"]["recipe"]
    assert "regressions.toml" in str(guidance("implement", "resume", first["next"]))
    audit = _call(capsys, root, "audit", expected=0)
    assert audit["adoption"] == first["adoption"]
    assert {"evidence", "supply"} <= {
        r["id"] for r in audit["capabilities"] if r["state"] == "local"
    }
    assert set(audit["adoption"]["challenged"]) == {"history", "duplication"}
    assert expected.isdisjoint(audit["adoption"]["pending"])
    scripts = root / "verification/check-local"
    scripts.write_text("pass\n")
    assert "supply" not in _call(capsys, root, "audit")["adoption"]["local_controls"]


def test_adapter_always_run_suite_validation_and_step_ordering():
    with pytest.raises(TypeError, match="always_run_suite"):
        adapter.prepare_commands({"always_run_suite": "yes"}, "python")
    settings = {"suite": ["pytest"], "always_run_suite": True, "checks": {"lint": ["ruff"]}}
    checks_only = {"engine": "python", "reports": ["checks.xml"], "checks": ["lint"]}
    steps = list(adapter._steps(checks_only, settings))
    assert [phase for phase, _ in steps] == ["suite", "check.lint"]
    with_junit = {"engine": "python", "reports": ["junit.xml", "checks.xml"], "checks": ["lint"]}
    junit_steps = list(adapter._steps(with_junit, settings))
    assert [phase for phase, _ in junit_steps].count("suite") == 1
