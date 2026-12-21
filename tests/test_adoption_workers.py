"""Several fresh copies share the constant trial without changing its verdict."""

import json
import sys

import pytest
from adoption_fixtures import GOOD, project, update

from slop_guard.adoption import fresh, prepared, rule_runner, rules, workers
from slop_guard.adoption.local import CheckError, FailureKind

RATES = (
    "def fee(minutes):\n    days = minutes // 1440\n"
    "    return days * 1200 + min(900, minutes % 1440)\n"
)
LOAD = "import runpy; fee = runpy.run_path('src/rates.py')['fee']; "
UPWARD = LOAD + "assert (fee(1440), fee(900), fee(901)) == (1200, 900, 900)"
CAPPED = LOAD + "assert (fee(1440), fee(1439)) == (1200, 900), 'wrong fee'"
WHOLE = "CI rejected 8 of 8 single changes, up and down by one, to 4 numbers"


def _start(root, monkeypatch, check: str, extra: str = "", install: list[str] = GOOD) -> None:
    monkeypatch.chdir(root)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.delenv("SLOP_GUARD_CHALLENGE", raising=False)
    monkeypatch.delenv(prepared.TRIALS, raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(root)
    (root / "src/rates.py").write_text(RATES)
    ci = [*GOOD[:-1], check]
    table = f"\n[python.ci]\nargv = {json.dumps(ci)}\ninstall = {json.dumps(install)}\n"
    (root / rules.MANIFEST).write_text(rules.template(("python",)) + table + extra)


def test_parallel_copies_report_the_same_survivor(tmp_path, monkeypatch, capsys):
    _start(tmp_path, monkeypatch, UPWARD, "jobs = 3\n")
    with pytest.raises(CheckError, match="accepted changed constants") as weak:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert weak.value.kind == FailureKind.MISSED_DEFECT
    assert "still passed after 1 of 8 single changes" in str(weak.value)
    assert "src/rates.py:2 1440 to 1439 at 'days = minutes // [1440]'" in str(weak.value)
    assert "Constant trial ran in 3 fresh copies at once." in capsys.readouterr().out
    assert (tmp_path / "src/rates.py").read_text() == RATES


def test_one_job_keeps_the_trial_in_a_single_copy(tmp_path, monkeypatch, capsys):
    _start(tmp_path, monkeypatch, CAPPED, "jobs = 1\n")
    rule_runner.execute(update(tmp_path), "python", "ci")
    out = capsys.readouterr().out
    assert WHOLE in out
    assert "fresh copies" not in out


def test_a_command_that_cannot_share_the_machine_runs_one_change_at_a_time(
    tmp_path, tmp_path_factory, monkeypatch, capsys
):
    lock = tmp_path_factory.mktemp("shared") / "lock"
    check = (
        f"import os, time; os.mkdir({str(lock)!r})\n"
        f"try:\n    time.sleep(0.5)\n    {CAPPED}\nfinally:\n    os.rmdir({str(lock)!r})"
    )
    _start(tmp_path, monkeypatch, check, "jobs = 3\n")
    rule_runner.execute(update(tmp_path), "python", "ci")
    out = capsys.readouterr().out
    assert "Constant trial ran one change at a time." in out
    assert "Set jobs = 1 in [python.ci]" in out
    assert WHOLE in out
    assert not lock.exists()


def test_copies_that_cannot_prepare_are_left_out(tmp_path, monkeypatch, capsys):
    refuse = [*GOOD[:-1], "import os, sys; sys.exit('guard-worker-' in os.getcwd())"]
    _start(tmp_path, monkeypatch, CAPPED, "jobs = 3\n", refuse)
    rule_runner.execute(update(tmp_path), "python", "ci")
    out = capsys.readouterr().out
    assert WHOLE in out
    assert "fresh copies" not in out


@pytest.mark.parametrize("jobs", [0, workers.MAX + 1, True, "2"])
def test_jobs_must_be_a_small_positive_integer(jobs):
    case = {"argv": ["make", "ci"], workers.KEY: jobs}
    with pytest.raises(ValueError, match=f"integer {workers.KEY} up to {workers.MAX}"):
        fresh.validate({fresh.KEY: case}, "python")
    fresh.validate({fresh.KEY: {**case, workers.KEY: workers.MAX}}, "python")
    assert workers.jobs({}) == min(workers.DEFAULT, workers.os.cpu_count() or 1)
