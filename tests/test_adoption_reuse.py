"""Check the boundaries between one-time setup, live controls and fresh defects."""

import json
import runpy
import sys
from pathlib import Path

import pytest
from adoption_fixtures import GOOD, PROBE, project, update

from slop_guard.adoption import adapter, challenges, costs, rules
from slop_guard.adoption.local import CheckError, FailureKind


def test_prepared_copies_survive_renames_without_sharing_edits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project(tmp_path)
    Path("src/rates.py").write_text("new_rate = 42\n")
    log = tmp_path.parent / (tmp_path.name + "-preparations")
    init = [*GOOD[:-1], "from pathlib import Path; Path('ready').write_text(str(Path.cwd()))"]
    count = [*GOOD[:-1], f"open({str(log)!r},'a').write('1')"]
    check = [
        *GOOD[:-1],
        (
            "from pathlib import Path; import runpy; "
            "assert Path('ready').read_text()==str(Path.cwd()); "
            "price=runpy.run_path('src/rates.py')['new_rate']; "
            "price==42 or Path('ready').unlink(); assert price==42,'wrong price'"
        ),
    ]
    Path(adapter.TASKS).write_text(
        f"[python]\nprepare={json.dumps([init, count])}\nreuse_preparation=true\n[python.checks]\n"
    )
    probe = PROBE.replace("PRICE", "{{id}}")
    Path(rules.MANIFEST).write_text(
        probe
        + probe.replace("examples", "feedback")
        + f"[python.checks]\nexamples={json.dumps(check)}\nfeedback={json.dumps(check)}"
    )
    update(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    checks = ["challenge.examples", "challenge.feedback"]
    plan = {"engine": "python", "reports": ["checks.xml"], "checks": checks}
    monkeypatch.setenv("SLOP_GUARD_PLAN", json.dumps(plan))
    monkeypatch.setenv("SLOP_GUARD_EVIDENCE", str(tmp_path))
    adapter.run_checks()
    assert log.read_text() == "11"
    assert Path("ready").exists()
    assert runpy.run_path("src/rates.py")["new_rate"] == 42
    assert all(key in Path("checks.xml").read_text() for key in checks)


def test_only_identical_positive_commands_can_share_a_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    command = [*GOOD[:-1], "open('runs','a').write('x')"]
    keys = [
        "installed.python.one",
        "adoption.library",
        "adoption.library.negative",
        "challenge.library",
    ]
    plan = {"engine": "python", "reports": ["checks.xml"], "checks": keys}
    settings = {"checks": dict.fromkeys(keys, command), "reuse_checks": True}
    adapter._run(plan, tmp_path, settings, None)
    assert Path("runs").read_text() == "xxx"
    assert costs.reused({"checks.xml": Path("checks.xml").read_text()}) == {keys[1]: keys[0]}


def test_ambiguous_edit_and_unrelated_yarn_failure_do_not_qualify(tmp_path):
    p = project(tmp_path)
    Path(tmp_path / "src/rates.py").write_text("a = 42\nb = 42\n")
    trial = challenges.Trial(tmp_path, "python", "feedback", GOOD)
    probe = {
        "source": "src/rates.py",
        "current": "{{id}} = 42",
        "defect": "{{id}} = 0",
        "capability": "feedback",
    }
    with pytest.raises(CheckError, match="one identifier"):
        trial.edit(p, probe)
    error = "in our cache (possible versions are empty). Missing entry in the lockfile"
    trial = challenges.Trial(tmp_path, "ts", "supply", [*GOOD[:-1], f"raise SystemExit({error!r})"])
    with pytest.raises(CheckError) as caught:
        trial.run("missing entry in the lockfile")
    assert caught.value.kind == FailureKind.WRONG_FAILURE
