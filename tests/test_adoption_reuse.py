"""Constants move both ways, hung runs stop, passing trials are reused, libraries get recipes."""

import json
import os
import subprocess
import sys
import time

import pytest
from adoption_fixtures import GOOD, project, update

from slop_guard.adoption import fresh, libraries, prepared, rule_runner, rules
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.adoption.sequence import _recipe

RATES = (
    "def fee(minutes):\n    days = minutes // 1440\n"
    "    return days * 1200 + min(900, minutes % 1440)\n"
)
LOOP = (
    "def fee(minutes):\n    total = 0\n    while minutes > 0:\n"
    "        minutes -= 1\n        total += 5\n    return total\n"
)
LOAD = "import runpy; fee = runpy.run_path('src/rates.py')['fee']; "
UPWARD = [*GOOD[:-1], LOAD + "assert (fee(1440), fee(900), fee(901)) == (1200, 900, 900)"]
CAPPED = [*GOOD[:-1], LOAD + "assert (fee(1440), fee(1439)) == (1200, 900), 'wrong fee'"]
COUNTED = [*GOOD[:-1], LOAD + "assert (fee(2), fee(0)) == (10, 0), 'wrong fee'"]
WHOLE = "CI rejected 8 of 8 single changes, one up and one down for each of 4 numbers"
PACKAGE = (
    '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
    '[project]\nname = "parcel"\nversion = "1.0"\n'
)


def _start(root, monkeypatch, source: str, ci: list[str]) -> None:
    monkeypatch.chdir(root)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.delenv("SLOP_GUARD_CHALLENGE", raising=False)
    monkeypatch.delenv(prepared.TRIALS, raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(root)
    (root / "src/rates.py").write_text(source)
    _declare(root, ci)


def _declare(root, ci: list[str]) -> None:
    table = f"\n[python.ci]\nargv = {json.dumps(ci)}\ninstall = {json.dumps(GOOD)}\n"
    (root / rules.MANIFEST).write_text(rules.template(("python",)) + table)


def test_a_day_length_that_only_breaks_downward_is_rejected(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch, RATES, UPWARD)
    with pytest.raises(CheckError, match="accepted changed constants") as weak:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert weak.value.kind == FailureKind.MISSED_DEFECT
    assert "still passed after 1 of 8 single changes" in str(weak.value)
    assert "src/rates.py:2 1440 to 1439 at 'days = minutes // [1440]'" in str(weak.value)
    assert " to 1441" not in str(weak.value)
    assert (tmp_path / "src/rates.py").read_text() == RATES


def test_a_passing_trial_is_reused_only_for_identical_files(
    tmp_path, tmp_path_factory, monkeypatch, capsys
):
    _start(tmp_path, monkeypatch, RATES, CAPPED)
    notes = tmp_path_factory.mktemp("trials")
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert "Reused" not in capsys.readouterr().out
    assert not list(notes.iterdir())
    monkeypatch.setenv(prepared.TRIALS, "relative/trials")
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert not (tmp_path / "relative").exists()
    monkeypatch.setenv(prepared.TRIALS, str(notes))
    rule_runner.execute(update(tmp_path), "python", "ci")
    first = capsys.readouterr().out
    assert WHOLE in first
    assert "Reused" not in first
    assert len(list(notes.iterdir())) == 1
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert "Reused for identical files. Constant trial. " + WHOLE in capsys.readouterr().out
    monkeypatch.setenv(prepared.TRIALS, prepared.OFF)
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert "Reused" not in capsys.readouterr().out
    monkeypatch.setenv(prepared.TRIALS, str(notes))
    weaker = [*GOOD[:-1], LOAD + "assert fee(1440) == 1200, 'wrong fee'"]
    _declare(tmp_path, weaker)
    with pytest.raises(CheckError, match="accepted changed constants"):
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert len(list(notes.iterdir())) == 1
    failing = [*GOOD[:-1], "raise SystemExit('style check failed')"]
    _declare(tmp_path, failing)
    monkeypatch.setattr(fresh, "remembered", lambda _note: "Constant trial. Forged.\n")
    with pytest.raises(CheckError, match="Project CI failed"):
        rule_runner.execute(update(tmp_path), "python", "ci")


def test_a_trial_cut_short_by_its_budget_is_not_remembered(
    tmp_path, tmp_path_factory, monkeypatch, capsys
):
    _start(tmp_path, monkeypatch, RATES, CAPPED)
    notes = tmp_path_factory.mktemp("trials")
    monkeypatch.setenv(prepared.TRIALS, str(notes))
    monkeypatch.setattr(fresh.constants, "BUDGET", -1)
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert "CI rejected 1 of 1 single changes" in capsys.readouterr().out
    assert not list(notes.iterdir())


def test_notes_are_pruned_and_unreadable_notes_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(prepared, "KEPT", 2)
    folder = tmp_path / "trials"
    for index in range(4):
        note = folder / f"note{index}"
        prepared.remember(note, f"summary {index}\n")
        os.utime(note, (index, index))
    assert sorted(path.name for path in folder.iterdir()) == ["note1", "note2", "note3"]
    assert prepared.remembered(folder / "note3") == "summary 3\n"
    assert prepared.remembered(folder / "note0") == ""
    assert prepared.remembered(folder) == ""
    assert prepared.remembered(None) == ""
    prepared.remember(None, "summary\n")
    prepared.remember(folder / "empty", "")
    assert not (folder / "empty").exists()
    (tmp_path / "file").write_text("occupied")
    prepared.remember(tmp_path / "file" / "note", "summary\n")
    (folder / "note3").write_bytes(b"\xff")
    assert prepared.remembered(folder / "note3") == ""


def test_the_project_command_cannot_see_where_trials_are_remembered(tmp_path, monkeypatch):
    monkeypatch.setenv(prepared.TRIALS, str(tmp_path))
    show = [*GOOD[:-1], f"import os; print(os.environ.get('{prepared.TRIALS}'))"]
    assert fresh.execute(tmp_path, show, 30).stdout == "None\n"


def test_a_hung_ci_run_is_stopped_together_with_its_children(tmp_path):
    nap = "import time; time.sleep(60)"
    child = f"import subprocess, time; p = subprocess.Popen([{sys.executable!r}, '-c', {nap!r}]); "
    slow = [*GOOD[:-1], child + "open('pid', 'w').write(str(p.pid)); time.sleep(60)"]
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        fresh.execute(tmp_path, slow, 2)
    assert time.monotonic() - start < 20
    pid = int((tmp_path / "pid").read_text())
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("The child of the hung command is still running.")


def test_a_change_that_makes_ci_hang_counts_as_rejected_within_a_short_limit(
    tmp_path, monkeypatch, capsys
):
    _start(tmp_path, monkeypatch, LOOP, COUNTED)
    monkeypatch.setattr(fresh, "SLACK", 1)
    monkeypatch.setattr(fresh, "FACTOR", 0)
    start = time.monotonic()
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert time.monotonic() - start < 30
    assert WHOLE in capsys.readouterr().out
    assert (tmp_path / "src/rates.py").read_text() == LOOP


def _library(root, manifest: str) -> None:
    project(root)
    (root / "pyproject.toml").write_text(manifest)
    (root / "src/parcel").mkdir()
    (root / "src/parcel/__init__.py").write_text("def price():\n    return 42\n")


def test_a_python_library_gets_recipes_that_need_no_command(tmp_path):
    _library(tmp_path, PACKAGE)
    candidate = inspect_project(tmp_path)
    assert list(libraries.shipped(candidate)) == ["python"]
    live = _recipe(candidate, "live")
    assert live.startswith("This project ships a library and no command")
    assert "set live under [python.checks]" in live
    assert "builds the wheel and installs it into a clean environment" in live
    assert "imports parcel by that name" in live
    assert 'capability = "live"' in live
    assert "python.cli" not in live
    startup = _recipe(candidate, "performance")
    assert "add [python.startup] with argv, output and budget_ms" in startup
    assert '"python", "-c", "import parcel; print(parcel.FUNCTION(ARGUMENTS))"]' in startup
    assert "slow_ms" not in startup
    assert "own run command" not in startup
    (tmp_path / "pdm.lock").write_text("")
    unmanaged = _recipe(inspect_project(tmp_path), "performance")
    assert (
        'argv = ["python", "-c", "import parcel; print(parcel.FUNCTION(ARGUMENTS))"].' in unmanaged
    )
    assert "Put this project's own run command first. No probe" in unmanaged
    assert "python.api" in _recipe(candidate, "library")
    assert libraries.recipe(candidate, "examples") == ""


def test_a_project_with_a_command_keeps_the_command_recipes(tmp_path):
    _library(tmp_path, PACKAGE + '[project.scripts]\nparcel = "parcel:price"\n')
    candidate = inspect_project(tmp_path)
    assert not libraries.shipped(candidate)
    assert "python.cli" in _recipe(candidate, "live")
    assert "slow_ms" in _recipe(candidate, "performance")


def test_a_project_that_is_not_installable_is_not_treated_as_a_library(tmp_path):
    assert not libraries.shipped(project(tmp_path))


def test_a_typescript_library_gets_pack_and_install_recipes(tmp_path):
    (tmp_path / "verification").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src/index.ts").write_text("export const price = 42\n")
    manifest = {"name": "@acme/parcel", "main": "dist/index.js"}
    (tmp_path / "package.json").write_text(json.dumps(manifest))
    (tmp_path / "package-lock.json").write_text("{}")
    (tmp_path / rules.MANIFEST).write_text(rules.template(("ts",)))
    candidate = inspect_project(tmp_path)
    assert candidate.engines == ("ts",)
    for key in ("live", "library"):
        text = _recipe(candidate, key)
        assert f"set {key} under [ts.checks]" in text
        assert "packs the package and installs the tarball into an empty package" in text
        assert "imports @acme/parcel by that name" in text
    startup = _recipe(candidate, "performance")
    assert "add [ts.startup] with argv, output and budget_ms" in startup
    assert "imports its built entry in a new Node process" in startup


def test_the_live_label_names_the_library_when_no_command_ships(tmp_path, monkeypatch):
    monkeypatch.setattr(rules, "_confirmed", lambda *_: {"live", "library"})
    _library(tmp_path, PACKAGE)
    labels = rules.challenged(inspect_project(tmp_path), {"python": {}})
    assert (
        labels["live"] == "Installed library journeys checked. Confirm the full journey inventory."
    )
    assert labels["library"].startswith("Installed API results checked.")
    (tmp_path / "pyproject.toml").write_text(
        PACKAGE + '[project.scripts]\nparcel = "parcel:price"\n'
    )
    labels = rules.challenged(inspect_project(tmp_path), {"python": {}})
    assert labels["live"].startswith("Installed CLI journeys checked.")
