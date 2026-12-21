"""Replay independent PTY commands with real exits, interrupts, and injected hangs."""

import json
import sys
import threading
import time

import pytest
from adoption_fixtures import PROBE, project, update

from slop_guard.adoption import rule_runner, rules, terminal
from slop_guard.adoption.local import CheckError

CLI = """
[[python.terminal]]
argv = %s
output = "status=0"
timeout_ms = 450
resize = [88, 24]
"""
PROBE_HANG = """
[[python.probe]]
capability = "terminal"
source = "src/rates.py"
current = "PRICE = 42"
slow = "import time; time.sleep(0.04 if {{once}} else 0)"
defect = "import time; time.sleep(10 if {{once}} else 0)"
failure = "terminal deadline exceeded"
"""


def test_terminal_contract_in_disposable_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    project(tmp_path)
    source = tmp_path / "src/rates.py"
    source.write_text("import sys\nassert sys.stdout.isatty()\nprint('status=0')\nPRICE = 42\n")
    path = tmp_path / rules.MANIFEST
    path.write_text(CLI % json.dumps([sys.executable, "-I", "src/rates.py"]) + PROBE_HANG)
    candidate = update(tmp_path)
    rule_runner.execute(candidate, "python", "terminal")
    rule_runner.execute(candidate, "python", "challenge.terminal")
    assert "PRICE = 42" in source.read_text()
    path.write_text(
        path.read_text().replace(
            "time.sleep(10 if {{once}} else 0)", "sys.exit('terminal deadline exceeded')"
        )
    )
    with pytest.raises(CheckError, match="result mismatch"):
        rule_runner.execute(candidate, "python", "challenge.terminal")


def test_private_panes_ignore_earlier_results_and_release_after_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("TMUX", "unrelated")
    first = {"argv": ["printf", "%s", "status=0; $(false)"], "output": "status=0; $(false)"}
    second = {
        "argv": [sys.executable, "-c", "print('bad input');exit(2)"],
        "contains": "bad input",
        "exit": 2,
    }
    interrupt = {
        "argv": [sys.executable, "-c", "import time;print('ready');time.sleep(10)"],
        "interrupt_after": "ready",
        "exit": 130,
        "contains": "ready",
    }
    terminal.run([first, second, interrupt])
    for case, message in [
        ({**second, "contains": "status=0"}, "result mismatch"),
        ({**first, "interrupt_after": "missing"}, "exited before"),
        ({"argv": ["sleep", "10"], "output": "", "timeout_ms": 50}, "deadline exceeded"),
    ]:
        with pytest.raises(ValueError, match=message):
            terminal.run([first, case])
    server = terminal.Server([sys.executable, "-c", "print('%2:1:0:')"], {})
    with pytest.raises(ValueError, match="Lost"):
        server.wait("%1", time.monotonic() + 2, "")
    with pytest.raises(ValueError, match="failed"):
        terminal.Server([sys.executable, "-c", "exit(2)"], {}).tmux("bad")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="tmux"):
        terminal.run([first])


def test_terminal_declarations_reject_missing_proof_and_duplicate_commands(tmp_path):
    candidate = project(tmp_path)
    path = tmp_path / rules.MANIFEST
    good = CLI % '["echo", "status=0"]'
    for text in (
        good,
        good.replace("450", "true") + PROBE_HANG,
        good + PROBE,
        good + PROBE_HANG + '[python.checks]\nterminal=["echo"]',
    ):
        path.write_text(text)
        with pytest.raises(ValueError, match="terminal"):
            rules.settings_for(candidate, "python")
    path.write_text(good + PROBE_HANG)
    with pytest.raises(ValueError, match="Existing"):
        rules.bind(candidate, "python", {"adoption.terminal": ["custom"]}, {})


def test_delay_is_independent_of_output_spelling(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    project(tmp_path)
    source = tmp_path / "src/rates.py"
    source.write_text("import sys\nassert sys.stdout.isatty()\nprint('status=0')\n")
    manifest = tmp_path / rules.MANIFEST
    command = CLI % json.dumps([sys.executable, "-I", "src/rates.py"])
    manifest.write_text(
        command.replace("timeout_ms = 450", "budget_ms = 150") + "probe_delay_ms = 30\n"
    )
    candidate = update(tmp_path)
    source.write_text(source.read_text().replace("'status=0'", "'status=', 0, sep=''"))
    rule_runner.execute(candidate, "python", "challenge.terminal")
    source.write_text("print('other')\n")
    with pytest.raises(CheckError, match="expected a pass"):
        rule_runner.execute(candidate, "python", "challenge.terminal")
    for delay in ("0", "true", "450"):
        manifest.write_text(command + f"probe_delay_ms = {delay}\n")
        with pytest.raises(ValueError, match="probe_delay_ms"):
            rules.settings_for(candidate, "python")


def test_only_a_real_timeout_proves_a_hang(tmp_path, monkeypatch):
    barrier = threading.Barrier(2, timeout=5)

    def simulate(cases, *, root):
        delay = int(cases[0]["argv"][4])
        assert cases[0]["timeout_ms"] == 200
        assert delay in (10, 1200)
        barrier.wait()
        if delay in failures:
            raise CheckError(terminal.FailureKind.CONTRACT_MISMATCH, "terminal deadline exceeded")

    monkeypatch.setattr(terminal, "run", simulate)
    for failing, expected in [
        ({10, 1200}, "Slow valid"),
        ({1200}, "Expected terminal"),
        (set(), "passed beyond"),
    ]:
        failures = failing
        with pytest.raises(CheckError, match=expected):
            terminal.challenge(tmp_path, {"argv": ["cli"], "probe_delay_ms": 10, "timeout_ms": 200})


def test_automatic_deadline_calibrates_once_for_both_controls(tmp_path, monkeypatch):
    case = {"argv": ["cli"], "output": "", "budget_ms": 6000, "probe_delay_ms": 5900}
    terminal.validate([case])
    assert terminal.timeout(case, 40) == 6370
    assert terminal.timeout(case, 9000) == 8000
    assert terminal.timeout({**case, "timeout_ms": 7000}, 999) == 7000
    for invalid in ({"budget_ms": True}, {"budget_ms": 89751}, {"probe_delay_ms": 6001}):
        with pytest.raises(ValueError, match="budget_ms"):
            terminal.validate([{**case, **invalid}])
    calls = []

    def check(server, command, end):
        calls.append(command)
        if command["argv"][-1] == "cli" and int(command["argv"][4]) > 6000:
            raise terminal.DeadlineExceededError(terminal.FailureKind.CONTRACT_MISMATCH, "timeout")

    monkeypatch.setattr(terminal.Server, "check", check)
    terminal.challenge(tmp_path, case)
    control, first, second = calls
    assert control["argv"][-1] == "pass"
    assert first["timeout_ms"] == second["timeout_ms"] > 6000
    assert "timeout_ms" not in case
