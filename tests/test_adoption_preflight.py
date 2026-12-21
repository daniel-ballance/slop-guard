"""Pre-flight rule CLI, ci --list preview, and anti-bypass verification guards."""

import json
import subprocess
import sys

import pytest
from adoption_fixtures import CHECK, GOOD, PROBE, project, update

from slop_guard.adoption import (
    adapter,
    cli,
    constants,
    fresh,
    prepared,
    replay,
    rule_runner,
    rules,
)
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.setup import TASKS


@pytest.fixture(autouse=True)
def _clear_verification_env(monkeypatch):
    for var in (*rule_runner.VERIFICATION_ENV, "SLOP_GUARD_TRIALS"):
        monkeypatch.delenv(var, raising=False)


def _setup_ci(tmp_path, source_text: str, extra_ci: str = "", *, engine: str = "python"):
    candidate = (
        project(tmp_path) if not (tmp_path / "verification").exists() else inspect_project(tmp_path)
    )
    if engine == "ts":
        (tmp_path / "package.json").write_text('{"name":"demo","version":"1.0.0"}\n')
        (tmp_path / "src/rates.ts").write_text(source_text)
        (tmp_path / POLICY).write_text(
            '[ts]\nsource_roots=["src"]\ntest_roots=["tests"]\n'
            '[python]\nsource_roots=["src"]\ntest_roots=["tests"]\n'
        )
        ci_block = f'[ts.ci]\nargv = ["node", "-e", "process.exit(0)"]\n{extra_ci}'
    else:
        (tmp_path / "src/rates.py").write_text(source_text)
        ci_block = f"[python.ci]\nargv = {json.dumps(GOOD)}\n{extra_ci}"
    (tmp_path / rules.MANIFEST).write_text(ci_block)
    return inspect_project(tmp_path), candidate


def test_help_mentions_rules_and_diagnostic_flags(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    assert "rules" in capsys.readouterr().out

    assert cli.main(["rules", "--help"]) == 0
    cli_help = capsys.readouterr().out
    assert "--list" in cli_help
    assert "--json" in cli_help
    assert "non-receipt" in cli_help.replace("-\n", "-")

    assert rule_runner.main(["--help"]) == 0
    runner_help = capsys.readouterr().out
    assert "--list" in runner_help
    assert "non-receipt" in runner_help.replace("-\n", "-")


def test_standalone_rules_execution_and_missing_task_binding(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    manifest.write_text(PROBE + f"[python.checks]\nexamples = {json.dumps(CHECK)}\n")
    update(tmp_path)

    assert cli.main(["rules", "python", "history"]) == 0
    assert rule_runner.main(["python", "challenge.examples"]) == 0
    assert rule_runner.main(["python", "unknown"]) == 1
    assert "Unknown project rule" in capsys.readouterr().err

    manifest.write_text(PROBE.replace("PRICE = 42", "PRICE = 41"))
    assert rule_runner.main(["python", "challenge.examples"]) == 81
    assert capsys.readouterr().err

    (tmp_path / TASKS).write_text("[python]\n[python.checks]\n")
    assert rule_runner.main(["python", "challenge.examples"]) == 1
    assert "Missing required check 'adoption.examples'" in capsys.readouterr().err


def test_ci_list_matches_selection_and_never_executes_side_effects(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    body = "\n".join(f"VALUE_{i} = {i * 10}" for i in range(1, 15))
    body += "\nDUP_A = 10\nDUP_B = 10\nFLOOR = max(0, VALUE_1 - 15)\n"
    body += f"LONG = {'x' * 70} + 999 + {'y' * 70}\n"
    extra = (
        '[[python.ci.equivalent]]\nsource = "src/rates.py"\n'
        'fragment = "FLOOR = max(0,"\nto = "-1"\n'
        'reason = "Lower bound never changes final output"\n'
    )
    candidate, _ = _setup_ci(tmp_path, body, extra)
    expected = constants.select(
        tmp_path, ["src/rates.py"], rules.settings_for(candidate, "python")["ci"]
    )

    def forbid(*_a, **_kw):
        msg = "side effect called during --list"
        raise AssertionError(msg)

    for target, attr in (
        (fresh, "run"),
        (prepared, "checkout"),
        (prepared, "record"),
        (prepared, "remember"),
        (replay, "_git"),
        (subprocess, "run"),
        (subprocess, "Popen"),
    ):
        monkeypatch.setattr(target, attr, forbid)

    before = (tmp_path / "src/rates.py").read_text()
    assert cli.main(["rules", "python", "ci", "--list"]) == 0
    text_out = capsys.readouterr().out
    assert "Preview only" in text_out
    assert "Constant trial." not in text_out
    assert "Reused" not in text_out
    assert "12 constants sampled" in text_out

    assert cli.main(["rules", "python", "ci", "--list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert data["non_receipt"] is True
    assert data["mode"] == "list"
    assert data["total_constants"] == expected.total
    assert data["sampled_constants"] == len(expected.chosen) == 12
    assert data["planned_changes"] == len(expected.changes)
    assert data["equivalent_changes"] == expected.waived == 1
    assert [(row["source"], row["old"], tuple(row["to"])) for row in data["constants"]] == [
        (row.source, row.old, tuple(new for item, new in expected.changes if item == row))
        for row in expected.chosen
    ]
    assert (tmp_path / "src/rates.py").read_text() == before


def test_ci_list_waiver_shift_ts_bigint_and_edge_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    lines = [f"A_{i} = {i}" for i in range(1, 14)]
    candidate, _ = _setup_ci(tmp_path, "\n".join(lines) + "\n")
    first = constants.select(
        tmp_path, ["src/rates.py"], rules.settings_for(candidate, "python")["ci"]
    )
    first_val = first.chosen[0].old
    waiver = (
        f'[[python.ci.equivalent]]\nsource = "src/rates.py"\n'
        f'fragment = "A_{first_val} = {first_val}"\n'
        'reason = "Full waiver shifts thirteenth constant into sample"\n'
    )
    _setup_ci(tmp_path, "\n".join(lines) + "\n", waiver)
    assert rule_runner.main(["python", "ci", "--list", "--json"]) == 0
    shifted = json.loads(capsys.readouterr().out)
    assert shifted["sampled_constants"] == 12
    assert shifted["equivalent_changes"] == 2
    assert first_val not in [item["old"] for item in shifted["constants"]]

    _setup_ci(tmp_path, "export const count = 0n;\n", engine="ts")
    assert rule_runner.main(["ts", "ci", "--list", "--json"]) == 0
    ts_data = json.loads(capsys.readouterr().out)
    assert ts_data["constants"][0]["old"] == "0n"
    assert ts_data["constants"][0]["to"] == ["1n", "(-1n)"]

    _setup_ci(tmp_path, "TITLE = 'no numbers here'\n")
    assert rule_runner.main(["python", "ci", "--list"]) == 0
    assert "No unwaived constants selected." in capsys.readouterr().out

    stale = (
        '[[python.ci.equivalent]]\nsource = "src/rates.py"\n'
        'fragment = "MISSING = 9"\nreason = "Stale constant entry test"\n'
    )
    _setup_ci(tmp_path, "PRICE = 0\n", stale)
    assert rule_runner.main(["python", "ci", "--list"]) == 81
    assert "Stale equivalent" in capsys.readouterr().err
    assert rule_runner.main(["python", "ci", "--list", "--json"]) == 81
    err_json = json.loads(capsys.readouterr().out)
    assert err_json["ok"] is False
    assert "Stale equivalent" in err_json["error"]

    (tmp_path / rules.MANIFEST).write_text("[python]\n")
    assert rule_runner.main(["python", "ci", "--list"]) == 1
    assert "No [python.ci]" in capsys.readouterr().err

    _setup_ci(tmp_path, "PRICE = 1\n")
    (tmp_path / "src/rates.py").unlink()
    assert rule_runner.main(["python", "ci", "--list"]) == 1
    assert "No production sources" in capsys.readouterr().err


def test_flag_validation_and_verification_anti_bypass(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    project(tmp_path)
    assert rule_runner.main(["python", "history", "--list"]) == 2
    assert "--list is only supported" in capsys.readouterr().err
    assert rule_runner.main(["python", "ci", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert rule_runner.main(["python"]) == 2
    assert capsys.readouterr().err

    for var in rule_runner.VERIFICATION_ENV:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv(var, "1")
            for bad in (
                ["python", "ci", "--list"],
                ["--help"],
                ["python", "ci", "--json"],
                ["python", "ci", "extra"],
            ):
                assert rule_runner.main(bad) == 2
                assert "not allowed during verification" in capsys.readouterr().err

    evidence = tmp_path / "evidence"
    evidence.mkdir()
    (tmp_path / rules.BRIDGE).write_text(rules.LAUNCH)
    forged = [sys.executable, "-I", rules.BRIDGE, "python", "ci", "--list"]
    (tmp_path / TASKS).write_text(
        f'[python]\n[python.checks]\n"adoption.ci" = {json.dumps(forged)}\n'
    )
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    monkeypatch.setenv("SLOP_GUARD_EVIDENCE", str(evidence))
    monkeypatch.setenv(
        "SLOP_GUARD_PLAN",
        json.dumps({"engine": "python", "reports": ["checks.xml"], "checks": ["adoption.ci"]}),
    )
    with pytest.raises(subprocess.CalledProcessError) as exc:
        adapter.run_checks()
    assert exc.value.returncode == 2


def test_standalone_ci_does_not_read_or_write_trial_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project(tmp_path)
    (tmp_path / "src/rates.py").write_text("PRICE = 42\n")
    check_py = [
        sys.executable,
        "-I",
        "-c",
        "import runpy; assert runpy.run_path('src/rates.py')['PRICE'] == 42",
    ]
    (tmp_path / rules.MANIFEST).write_text(
        f"[python.ci]\nargv = {json.dumps(check_py)}\ninstall = {json.dumps(GOOD)}\n"
    )
    replay._git(tmp_path, "add", ".")
    replay._git(
        tmp_path, "-c", "user.name=A", "-c", "user.email=a@example.org", "commit", "-m", "feat: ci"
    )
    trials_dir = tmp_path / "trials-cache"
    monkeypatch.setenv("SLOP_GUARD_TRIALS", str(trials_dir))

    assert rule_runner.main(["python", "ci"]) == 0
    assert not trials_dir.exists()

    monkeypatch.setenv("SLOP_GUARD_PLAN", "{}")
    assert rule_runner.main(["python", "ci"]) == 0
    assert trials_dir.is_dir()
    assert len(list(trials_dir.iterdir())) == 1


def test_system_exit_not_caught_from_execute_or_converted_to_zero(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    project(tmp_path)

    for code in ("boom", 1, False):

        def fail_execute(*_a, _code=code, **_kw):
            raise SystemExit(_code)

        monkeypatch.setattr(rule_runner, "execute", fail_execute)
        with pytest.raises(SystemExit) as exc:
            rule_runner.main(["python", "history"])
        assert exc.value.code == code

    for code in ("bad-parse", 2, False):

        def fail_parse(_self, _args, _code=code):
            raise SystemExit(_code)

        monkeypatch.setattr(rule_runner._Parser, "parse_args", fail_parse)
        with pytest.raises(SystemExit) as exc:
            rule_runner.main(["python", "history"])
        assert exc.value.code == code
