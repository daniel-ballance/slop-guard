"""Disposable copies are prepared once, restored exactly and never trusted on failure."""

import json
import subprocess
import sys

import pytest
from adoption_fixtures import GOOD, project

from slop_guard.adoption import (
    fresh,
    local,
    preparation,
    prepared,
    renames,
    replay,
    scripts,
    trials,
)
from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.adoption.stacks import MANAGERS

SOURCE = "def fee(minutes):\n    days = minutes // 1440\n    return days * 1200\n"
CLASH = SOURCE + "\n\ndef spare(days_renamed):\n    return days_renamed\n"
PROBE = {
    "capability": "examples",
    "source": "src/rates.py",
    "current": "return days * 1200",
    "defect": "return days * 1300",
    "failure": "wrong fee",
}
FAIL = [*GOOD[:-1], "raise SystemExit('no lock file')"]
ABSENT = ["/nonexistent/guard-test-binary"]
POETRY = MANAGERS["python"]["poetry"]
NPM = MANAGERS["ts"]["npm"]
INCONCLUSIVE = "Rename trial inconclusive. CI did not pass after a neutral rename.\n"


def _plain(root, source=SOURCE):
    (root / "src").mkdir()
    (root / "src/rates.py").write_text(source)
    return inspect_project(root)


def _launch(monkeypatch, *spec, negative=False):
    mode = "negative" if negative else "positive"
    monkeypatch.setattr(sys, "argv", ["check-local", json.dumps(spec), mode])
    local.check_local()


def test_preparation_is_saved_once_and_restored_without_later_edits(tmp_path, monkeypatch, capsys):
    repo, cache = tmp_path / "repo", (tmp_path / "cache").resolve()
    repo.mkdir()
    cache.mkdir()
    project(repo)
    tip = replay._git(repo, "rev-parse", "HEAD").decode().strip()
    monkeypatch.setenv(prepared.CACHE, str(cache))
    steps = [["uv", "sync", "--locked"]]
    with prepared.checkout(repo, tip, reuse=True) as copy:
        assert copy == cache / "candidate"
        with prepared.snapshot(copy, steps) as restored:
            assert restored is False
            (copy / ".venv").mkdir()
            (copy / ".venv/ready").write_text("installed\n")
        (copy / "src/rates.py").write_text("PRICE = 43\n")
    assert [path.is_dir() for path in cache.iterdir()] == [True]
    with prepared.checkout(repo, tip, reuse=True) as copy:
        with prepared.snapshot(copy, steps) as restored:
            assert restored is True
        assert (copy / ".venv/ready").read_text() == "installed\n"
        assert (copy / "src/rates.py").read_text() == "PRICE = 42\n"
        assert replay._git(copy, "rev-parse", "origin/main").decode().strip() == tip
    assert len(list(cache.iterdir())) == 1
    assert capsys.readouterr().out.count("Guard preparation ") == 2


def test_a_changed_candidate_or_recipe_is_never_restored_from_another_snapshot(
    tmp_path, monkeypatch, capsys
):
    repo, cache = tmp_path / "repo", (tmp_path / "cache").resolve()
    repo.mkdir()
    cache.mkdir()
    project(repo)
    tip = replay._git(repo, "rev-parse", "HEAD").decode().strip()
    monkeypatch.setenv(prepared.CACHE, str(cache))
    first = [["uv", "sync", "--locked"]]
    for steps, source in ((first, "PRICE = 42\n"), ([["poetry", "install"]], "PRICE = 42\n")):
        (repo / "src/rates.py").write_text(source)
        with (
            prepared.checkout(repo, tip, reuse=True) as copy,
            prepared.snapshot(copy, steps) as restored,
        ):
            assert restored is False
    (repo / "src/rates.py").write_text("PRICE = 50\n")
    with prepared.checkout(repo, tip, reuse=True) as copy:
        with prepared.snapshot(copy, first) as restored:
            assert restored is False
        assert (copy / "src/rates.py").read_text() == "PRICE = 50\n"
    assert len(list(cache.iterdir())) == 3
    capsys.readouterr()
    with prepared.checkout(repo, tip, reuse=False) as copy:
        assert cache not in copy.parents
        with prepared.snapshot(copy, first) as restored:
            assert restored is False
    with (
        prepared.checkout(repo, tip, reuse=True) as copy,
        prepared.snapshot(copy, []) as restored,
    ):
        assert restored is False
    assert len(list(cache.iterdir())) == 3
    assert capsys.readouterr().out == ""


def test_a_complete_regression_copy_requires_git(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="Preparing a complete regression checkout requires Git"):
        preparation.regression_copy(tmp_path / "work")
    assert not (tmp_path / "work").exists()
    project(tmp_path)
    monkeypatch.chdir(tmp_path / "src")
    work = tmp_path.parent / (tmp_path.name + "-work")
    assert preparation.regression_copy(work) == work / "src"
    assert (work / "src/rates.py").read_text() == "PRICE = 42\n"


def test_a_failed_install_step_reports_the_end_of_its_output(tmp_path):
    fresh.installed(tmp_path, GOOD, 30)
    with pytest.raises(ValueError, match="no lock file"):
        fresh.installed(tmp_path, FAIL, 30)
    noisy = [*GOOD[:-1], "print('x' * 5000); raise SystemExit('frozen install failed')"]
    with pytest.raises(ValueError, match="frozen install failed") as failed:
        fresh.installed(tmp_path, noisy, 30)
    assert len(str(failed.value)) == 3000


def test_a_ci_command_that_times_out_does_not_pass(tmp_path):
    slow = [*GOOD[:-1], "import time; time.sleep(30)"]
    assert fresh._passes(tmp_path, {"argv": slow}, 1) is False
    assert fresh._passes(tmp_path, {"argv": GOOD}, 30) is True
    assert fresh._passes(tmp_path, {"argv": FAIL}, 30) is False


def test_clean_ci_needs_git_history_and_production_sources(tmp_path, monkeypatch):
    monkeypatch.delenv("SLOP_GUARD_CHALLENGE", raising=False)
    settings = {"ci": {"argv": GOOD, "install": GOOD}}
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ValueError, match="Clean CI needs Git history and production sources"):
        fresh.run(_plain(plain), "python", settings, "HEAD")
    tracked = tmp_path / "tracked"
    tracked.mkdir()
    candidate = project(tracked)
    (tracked / "src/rates.py").unlink()
    with pytest.raises(ValueError, match="Review source_roots"):
        fresh.run(inspect_project(tracked), "python", settings, "HEAD")
    assert "src/rates.py" in candidate.files


def test_a_script_that_cannot_start_or_fails_does_not_pass(tmp_path):
    assert trials.passes(tmp_path, GOOD) is True
    assert trials.passes(tmp_path, FAIL) is False
    assert trials.passes(tmp_path, ABSENT) is False


def test_a_rename_never_reuses_a_name_already_in_the_file():
    renamed = renames._renamed("days = minutes\nself.days = days + 1\n", {"days"}, "python")
    assert renamed == "days_renamed = minutes\nself.days = days_renamed + 1\n"
    assert renames._renamed("const total = 1\n", {"total"}, "ts") == "const totalRenamed = 1\n"
    assert renames._renamed(CLASH, {"days"}, "python") is None
    assert renames._renamed("let total = 1, totalRenamed = 2\n", {"total"}, "ts") is None


@pytest.mark.parametrize(
    ("source", "argv"),
    [(CLASH, GOOD), (SOURCE, ABSENT), (SOURCE, FAIL), ("PRICE = 42\n", GOOD)],
)
def test_a_rename_trial_is_inconclusive_unless_ci_passes_on_the_renamed_copy(
    tmp_path, capsys, source, argv
):
    _plain(tmp_path, source)
    copy = renames.Copy(tmp_path, "python", {"argv": argv})
    quoted = [scripts.Quote("scripts/check.py", "src/rates.py", "days", "days * 1200")]
    ran = []

    def check() -> str:
        ran.append("check")
        return "failed"

    assert renames._attempt(copy, {"src/rates.py": {"days"}}, {"check": check}) is None
    renames._scripts(copy, quoted, {"adoption.examples": GOOD})
    assert capsys.readouterr().out == INCONCLUSIVE
    assert (tmp_path / "src/rates.py").read_text() == source
    assert ran == []


def test_a_passing_rename_reports_only_checks_that_stop_working(tmp_path, capsys):
    _plain(tmp_path)
    copy = renames.Copy(tmp_path, "python", {"argv": GOOD})
    reads = [
        *GOOD[:-1],
        "import pathlib; assert 'days =' in pathlib.Path('src/rates.py').read_text()",
    ]
    quoted = [scripts.Quote("scripts/check.py", "src/rates.py", "days", "days = minutes")]
    renames._scripts(copy, quoted, {"adoption.stable": GOOD})
    assert capsys.readouterr().out == ""
    with pytest.raises(CheckError, match=r"Brittle check adoption\.examples") as brittle:
        renames._scripts(copy, quoted, {"adoption.examples": reads, "adoption.stable": GOOD})
    assert brittle.value.kind == FailureKind.BRITTLE_CHECK
    assert "After renaming local ['days'] in src/rates.py" in str(brittle.value)
    assert "scripts/check.py quotes 'days = minutes'" in str(brittle.value)
    assert "adoption.stable" not in str(brittle.value)
    assert (tmp_path / "src/rates.py").read_text() == SOURCE


def test_probe_rename_trials_need_a_bound_positive_command(tmp_path, capsys):
    candidate = _plain(tmp_path)
    (tmp_path / "verification").mkdir()
    named = scripts.named(candidate, "python", [PROBE])
    copy = renames.Copy(tmp_path, "python", {"argv": FAIL})
    for tasks in ("[python.checks]\n", '[python.checks]\n"adoption.examples" = "pytest"\n'):
        (tmp_path / TASKS).write_text(tasks)
        renames._probes(candidate, copy, [PROBE], named)
        assert capsys.readouterr().out == ""
    (tmp_path / TASKS).write_text(f'[python.checks]\n"adoption.examples" = {json.dumps(GOOD)}\n')
    renames._probes(candidate, copy, [PROBE], named)
    assert capsys.readouterr().out == INCONCLUSIVE
    assert (tmp_path / "src/rates.py").read_text() == SOURCE


def test_script_trials_require_git_history_only_when_there_is_something_to_try(tmp_path):
    candidate = _plain(tmp_path)
    renames.run(candidate, "python", {"probe": [PROBE]}, "HEAD")
    renames.run(candidate, "python", {"ci": {"argv": GOOD}}, "HEAD")
    with pytest.raises(ValueError, match="Script trials require Git history"):
        renames.run(candidate, "python", {"ci": {"argv": GOOD}, "probe": [PROBE]}, "HEAD")


def test_the_poetry_lock_probe_adds_a_dependency_and_keeps_the_version(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = []

    def stale(work, args):
        seen.append((args, (work / "pyproject.toml").read_text()))
        return subprocess.CompletedProcess(args, 1, "", POETRY.stale)

    created = []
    monkeypatch.setattr(local, "_success", lambda _work, args: created.append(args))
    monkeypatch.setattr(local, "_run", stale)
    _launch(monkeypatch, "python", "supply", "poetry", negative=True)
    assert created == [["poetry", "lock"], ["poetry", "check", "--lock"]]
    manifest = '[project]\nname="lock-probe"\nversion="1"\nrequires-python=">=3.12"\n'
    assert seen == [
        (["poetry", "check", "--lock"], manifest + 'dependencies=["guard-probe==1.0"]\n')
    ]
    monkeypatch.setattr(
        local, "_run", lambda *_: subprocess.CompletedProcess([], 1, "", "needs to be updated")
    )
    with pytest.raises(ValueError, match=r"Expected a stale lock rejection from \['poetry'"):
        _launch(monkeypatch, "python", "supply", "poetry", negative=True)


def test_the_npm_lock_probe_installs_a_local_package_without_the_registry(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = []

    def stale(work, args):
        local_package = json.loads((work / "guard-probe/package.json").read_text())
        seen.append((args[:2], json.loads((work / "package.json").read_text()), local_package))
        return subprocess.CompletedProcess(args, 1, NPM.stale, "")

    monkeypatch.setattr(local, "_success", lambda *_: None)
    monkeypatch.setattr(local, "_run", stale)
    _launch(monkeypatch, "ts", "supply", "npm", negative=True)
    assert seen == [
        (
            ["npm", "ci"],
            {"private": True, "dependencies": {"guard-probe": "file:./guard-probe"}},
            {"name": "guard-probe", "version": "1.0.0"},
        )
    ]


def test_poetry_regressions_run_with_the_environment_selected_from_the_lock(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "parcel"\nversion = "1"\n\n'
        '[tool.poetry.extras]\npostgres = ["psycopg"]\n'
    )
    (tmp_path / "uv.lock").touch()
    with pytest.raises(ValueError, match="Review the regression runner against the current lock"):
        _launch(monkeypatch, "python", "feedback", "poetry")
    (tmp_path / "uv.lock").rename(tmp_path / "poetry.lock")
    workflows = tmp_path / ".github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text(
        "jobs:\n  test:\n    steps:\n      - run: poetry install --extras postgres\n"
        "      - run: poetry run pytest\n"
    )
    used = []
    monkeypatch.setattr(
        local,
        "_regressions",
        lambda _folder, manager, *, negative: used.append((manager, negative)),
    )
    _launch(monkeypatch, "python", "feedback", "poetry", negative=True)
    ((manager, negative),) = used
    assert negative is True
    assert manager.install == (*POETRY.install, "--extras", "postgres")
    assert manager.prepare == manager.install
