"""Check that timing probes exercise the real command and both sides of its budget."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from adoption_fixtures import CHECK, PROBE, project, update

from slop_guard.adoption import budgets, challenges, rule_runner, rules, startup, timing
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.adoption.setup import TASKS

CLOCK = """
[[python.probe]]
capability = "performance"
slow_ms = 1250
defect_ms = 2500
failure = "budget exceeded"
[python.checks]
performance = """
BUDGET = """import sys
if len(sys.argv) == 2:
    assert sys.argv[1].startswith("--guard-elapsed-ms=")
    assert int(sys.argv[1].split("=")[1]) <= 2000, 'budget exceeded'
"""


def test_clock_runs_real_check_and_both_budget_cases(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    manifest.write_text(CLOCK + json.dumps([sys.executable, "-I", "-c", BUDGET]))
    candidate = update(tmp_path)
    rule_runner.execute(candidate, "python", "challenge.performance")
    linked = CLOCK.replace("slow_ms", 'argv = ["post"]\nbudget_ms = 2000\nslow_ms')
    manifest.write_text(linked + json.dumps([sys.executable, "-I", "-c", BUDGET]))
    rule_runner.execute(candidate, "python", "challenge.performance")
    for body, kind in (
        (BUDGET.replace("2000", "1999"), FailureKind.FAILED_CONTROL),
        (BUDGET.replace("2000", "2001"), FailureKind.MISSED_DEFECT),
        ("pass", FailureKind.MISSED_DEFECT),
        (BUDGET.replace("2000", "500"), FailureKind.FAILED_CONTROL),
        (BUDGET.replace("budget exceeded", "crash"), FailureKind.WRONG_FAILURE),
        ("raise SystemExit(1)", FailureKind.FAILED_CONTROL),
    ):
        manifest.write_text(linked + json.dumps([sys.executable, "-I", "-c", body]))
        with pytest.raises(CheckError) as caught:
            rule_runner.execute(candidate, "python", "challenge.performance")
        assert caught.value.kind == kind
    (tmp_path / TASKS).write_text("[python.checks]\n'adoption.performance'=['other']")
    with pytest.raises(ValueError, match="Invalid positive command"):
        rule_runner.execute(candidate, "python", "challenge.performance")


def test_timing_probes_reject_ambiguous_or_invalid_settings(tmp_path):
    candidate = project(tmp_path)
    clock = CLOCK + '["node", "check.mjs"]'
    for text in (
        clock.replace("1250", "true"),
        clock.replace("2500", "1250"),
        clock.replace("1250", "-1"),
        clock.replace("performance", "terminal"),
        clock.replace("[python.checks]", "source='file'\n[python.checks]"),
        clock.split("[python.checks]")[0],
        PROBE.replace("43", "{{once}}"),
        PROBE.replace("examples", "terminal").replace("43", "{{once}} or {{once}}"),
    ):
        (tmp_path / rules.MANIFEST).write_text(text)
        with pytest.raises(ValueError, match=r"once|slow_ms"):
            rules.settings_for(candidate, "python")


def test_once_is_atomic_across_processes_and_required_per_edit(tmp_path):
    with timing.replacement("python", "print({{once}})", slow=True) as code:

        def run(_):
            return subprocess.check_output([sys.executable, "-I", "-c", code], text=True)

        with ThreadPoolExecutor(max_workers=3) as executor:
            assert sorted(executor.map(run, range(3))) == ["False\n", "False\n", "True\n"]
    with (
        pytest.raises(CheckError, match="never ran"),
        timing.replacement("ts", "if ({{once}}) run()", slow=True),
    ):
        pass
    candidate = project(tmp_path)
    trial = challenges.Trial(tmp_path, "python", "terminal", CHECK)
    case = {
        "source": "src/rates.py",
        "current": "42",
        "slow": "42 if {{once}} else 42",
        "defect": "43 if {{once}} else 42",
        "failure": "wrong price",
    }
    trial.edit(candidate, case)
    for field, value in (("slow", "42 or {{once}}"), ("defect", "43 or {{once}}")):
        with pytest.raises(CheckError, match="never ran"):
            trial.edit(candidate, {**case, field: value})
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n"


def test_startup_budget_uses_unrounded_elapsed_time(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    args = json.dumps([sys.executable, "-I", "-c", "print(42)"])
    case = f'argv={args}\noutput="42"\nbudget_ms=2000\n'
    subprocess.run(["uv", "lock", "--offline"], check=True)
    manifest.write_text("[python.startup]\n" + case)
    candidate = update(tmp_path)
    rule_runner.execute(candidate, "python", "challenge.performance")
    manifest.write_text("[[python.terminal]]\nprobe_delay_ms=100\n" + case)
    ruleset = rules.settings_for(candidate, "python")
    assert list(budgets.limits(ruleset).values()) == [[2000]]
    samples = iter([0, 2_000_000_000, 100, 2_000_000_101, 0, 2_000_500_000, 0, 0])
    monkeypatch.setattr(startup, "time", SimpleNamespace(monotonic_ns=lambda: next(samples)))
    rule_runner.execute(candidate, "python", "performance")
    for _ in range(2):
        with pytest.raises(CheckError, match="budget exceeded"):
            rule_runner.execute(candidate, "python", "performance")
    manifest.write_text("[python.startup]\n" + case.replace('output="42"', 'output="43"'))
    with pytest.raises(CheckError, match="result mismatch"):
        rule_runner.execute(candidate, "python", "performance")
    for extra in ("timeout_ms=2000", "exit=2", 'interrupt_after="ready"'):
        manifest.write_text("[[python.terminal]]\nprobe_delay_ms=100\n" + case + extra)
        with pytest.raises(ValueError, match="budget_ms"):
            rules.settings_for(candidate, "python")
    for invalid in (
        "exit=0",
        "[python.checks]\nperformance=['other']",
        "[[python.terminal]]\n" + case,
    ):
        manifest.write_text("[python.startup]\n" + case + invalid)
        with pytest.raises(ValueError, match=r"startup|built-in"):
            rules.settings_for(candidate, "python")


def test_challenge_detects_early_late_and_unrelated_startup_failures(monkeypatch):
    for shift, expected in [
        (-1, FailureKind.FAILED_CONTROL),
        (1, FailureKind.MISSED_DEFECT),
        (0, FailureKind.WRONG_FAILURE),
    ]:

        def broken(elapsed, budget, shift=shift):
            if elapsed > budget * startup.NS_PER_MS + shift:
                raise CheckError(FailureKind.CONTRACT_MISMATCH, "unrelated")

        monkeypatch.setattr(startup, "enforce", broken)
        with pytest.raises(CheckError) as error:
            startup.challenge({"budget_ms": 2000})
        assert error.value.kind == expected
