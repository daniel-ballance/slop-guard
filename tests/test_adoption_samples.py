"""Scanner-chosen constant changes, probe renames and plain CI failures need honest answers."""

import json
import sys
from pathlib import Path

import pytest
from adoption_fixtures import GOOD, project, update

from slop_guard.adoption import constants, diagnostics, rule_review, rule_runner, rules, scripts
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.adoption.progress import progress
from slop_guard.adoption.sequence import _recipe

SOURCE = "def fee(minutes):\n    days = minutes // 1440\n    return days * 1200\n"
RATES = (
    "def fee(minutes):\n    days = minutes // 1440\n"
    "    return days * 1200 + min(900, minutes % 1440)\n"
)
LOAD = "import runpy; fee = runpy.run_path('src/rates.py')['fee']; "
DAY = [*GOOD[:-1], LOAD + "assert fee(1440) == 1200, 'wrong fee'"]
CAPPED = [*GOOD[:-1], LOAD + "assert (fee(1440), fee(1439)) == (1200, 900), 'wrong fee'"]
LOOSE = [*GOOD[:-1], LOAD + "assert fee(1440) == 1200 and fee(1439) < 1200, 'wrong fee'"]


def _start(tmp_path, monkeypatch, source: str) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.delenv("SLOP_GUARD_CHALLENGE", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    (tmp_path / "src/rates.py").write_text(source)


def _rules(root: Path, ci: list[str] | None, extra: str = "") -> None:
    table = ""
    if ci is not None:
        table = f"\n[python.ci]\nargv = {json.dumps(ci)}\ninstall = {json.dumps(GOOD)}\n"
    (root / rules.MANIFEST).write_text(rules.template(("python",)) + table + extra)


def _probe(current: str, defect: str) -> str:
    return (
        f"\n[python.checks]\nexamples = {json.dumps(DAY)}\n\n[[python.probe]]\n"
        'capability = "examples"\nsource = "src/rates.py"\n'
        f"current = {json.dumps(current)}\ndefect = {json.dumps(defect)}\n"
        'failure = "wrong fee"\n'
    )


def test_ci_must_reject_each_sampled_constant_change(tmp_path, monkeypatch, capsys):
    _start(tmp_path, monkeypatch, RATES)
    _rules(tmp_path, DAY)
    with pytest.raises(CheckError, match="accepted changed constants") as weak:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert weak.value.kind == FailureKind.MISSED_DEFECT
    assert "src/rates.py:3 900 to 901 at 'return days * 1200 + min([900], " in str(weak.value)
    assert "src/rates.py:3 900 to 899 at " in str(weak.value)
    assert "src/rates.py:2 1440 to 1439 at 'days = minutes // [1440]'" in str(weak.value)
    assert "1440 to 1441" not in str(weak.value)
    assert "1200 to" not in str(weak.value)
    assert "[[python.ci.equivalent]]" in str(weak.value)
    assert (tmp_path / "src/rates.py").read_text() == RATES
    assert "3 of 8 single changes" in str(weak.value)
    capsys.readouterr()
    _rules(tmp_path, CAPPED)
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert (
        "CI rejected 8 of 8 single changes, up and down by one, to 4 numbers "
        "sampled from 4. 0 changes declared equivalent."
    ) in capsys.readouterr().out
    assert "raises and lowers sampled production numbers by one" in _recipe(update(tmp_path), "ci")


def test_an_equivalent_constant_needs_one_number_and_a_reason(tmp_path, monkeypatch, capsys):
    _start(tmp_path, monkeypatch, RATES)
    entry = (
        '\n[[python.ci.equivalent]]\nsource = "src/rates.py"\nfragment = "min(900,"\n'
        'reason = "The cap is covered by a hosted contract test"\n'
    )
    _rules(tmp_path, LOOSE, entry)
    candidate = update(tmp_path)
    settings = rules.settings_for(candidate, "python")
    notes = rule_review.warnings(candidate, "python", settings)
    assert any("declares 1 constants equivalent" in note for note in notes)
    rule_runner.execute(candidate, "python", "ci")
    assert "rejected 6 of 6 single changes, up and down by one, to 3 numbers sampled from 4. 2" in (
        capsys.readouterr().out
    )
    _rules(tmp_path, LOOSE, entry + 'to = "901"\n')
    with pytest.raises(CheckError, match="accepted changed constants") as half:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert "still passed after 1 of 7 single changes: src/rates.py:3 900 to 899 at" in str(
        half.value
    )
    assert "reason and to set to the changed value" in str(half.value)
    capsys.readouterr()
    _rules(tmp_path, LOOSE, entry + 'to = "901"\n' + entry + 'to = "899"\n')
    rule_runner.execute(update(tmp_path), "python", "ci")
    assert "rejected 6 of 6 single changes, up and down by one, to 3 numbers sampled from 4. 2" in (
        capsys.readouterr().out
    )
    _rules(tmp_path, LOOSE, entry + 'to = "905"\n')
    with pytest.raises(CheckError, match="is not a change Slop Guard makes to 900") as other:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert other.value.kind == FailureKind.STALE_PROBE
    assert "Use one of 901, 899 or omit to." in str(other.value)
    for stale in ("min(901,", "days * 1200 + min(900,", "return"):
        _rules(tmp_path, DAY, entry.replace("min(900,", stale))
        with pytest.raises(CheckError, match="Stale equivalent constant") as error:
            rule_runner.execute(update(tmp_path), "python", "ci")
        assert error.value.kind == FailureKind.STALE_PROBE
    for bad in (
        entry.replace("The cap is covered by a hosted contract test", "equivalent"),
        entry.replace('fragment = "min(900,"', "fragment = 900"),
        entry + "line = 3\n",
        entry + "to = 901\n",
        '\n[python.ci.equivalent]\nsource = "src/rates.py"\n',
    ):
        _rules(tmp_path, DAY, bad)
        with pytest.raises(ValueError, match=r"python\.ci\.equivalent"):
            rules.settings_for(update(tmp_path), "python")


def test_a_change_below_zero_can_be_named_with_or_without_brackets():
    text = "LOW = max(0, 3)\n"
    rows = constants.found("a.py", text)
    for name in ("-1", "(-1)"):
        entry = {"source": "a.py", "fragment": "max(0,", "reason": "never below", "to": name}
        assert constants._waived(rows, {"a.py": text}, [entry]) == {(rows[0], "(-1)")}


def test_constants_skip_text_comments_and_unusual_literals():
    python = '"""Tier 3."""\nLIMIT = 1_000 + 0x10 + 2.5\nFLAG = True\nNOTE = "9 items"\n'
    assert [(row.old, row.new) for row in constants.found("a.py", python)] == [
        ("1_000", ("1001", "999")),
        ("0x10", ("17", "15")),
        ("2.5", ("3.5", "1.5")),
    ]
    assert [row.new for row in constants.found("a.py", "LOW = 0\nHUGE = 1e300\n")] == [
        ("1", "(-1)")
    ]
    assert constants.found("a.py", "def broken(:\n") == []
    ts = (
        "// 99 retries\nconst label = 'top 5'\nconst note = `page ${7}`\n"
        "const rate = 0.8 * 1_000 + 0x10 + 1e3 + 10n + 007 /* 4 */\n"
        "export const cap = Math.min(1200, blocks[0] * 125)\n"
    )
    assert [(row.old, row.new) for row in constants.found("a.ts", ts)] == [
        ("0.8", ("1.8", "(-0.19999999999999996)")),
        ("1_000", ("1001", "999")),
        ("0x10", ("17", "15")),
        ("1e3", ("1001.0", "999.0")),
        ("10n", ("11n", "9n")),
        ("1200", ("1201", "1199")),
        ("0", ("1", "(-1)")),
        ("125", ("126", "124")),
    ]
    assert [row.new for row in constants.found("a.ts", "x = 0x0 - 0n + 1e300\n")] == [
        ("1", "(-1)"),
        ("1n", "(-1n)"),
    ]
    many = "".join(f"V{i} = {i + 2}\n" for i in range(40)) + "W = 3\nX = 3\n"
    chosen = constants.sample(constants.found("a.py", many))
    assert len(chosen) == constants.SAMPLES
    assert chosen == constants.sample(constants.found("a.py", many))
    assert len({(row.start, row.old) for row in chosen}) == constants.SAMPLES


def test_a_plain_ci_failure_is_not_blamed_on_the_fresh_checkout(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch, SOURCE)
    failing = [*GOOD[:-1], "raise SystemExit('style check: src/rates.py would be reformatted')"]
    _rules(tmp_path, failing)
    with pytest.raises(CheckError, match="Project CI failed") as plain:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert plain.value.kind == FailureKind.CI_FAILED
    assert "would be reformatted" in str(plain.value)
    assert "and again in this prepared copy" in str(plain.value)
    assert "If it passes in your working copy" in str(plain.value)
    (tmp_path / ".gitignore").write_text("dist/\n")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/ready").write_text("built earlier\n")
    built = [*GOOD[:-1], "from pathlib import Path; assert Path('dist/ready').is_file()"]
    _rules(tmp_path, built)
    with pytest.raises(CheckError, match="Clean CI failed") as stale:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert stale.value.kind == FailureKind.FAILED_CONTROL
    assert "yet passes in this prepared copy, where earlier steps have run" in str(stale.value)
    plan = {"engine": "python", "reports": ["checks.xml"], "checks": ["adoption.ci"]}
    command = rules.command("python", "ci")
    candidate = update(tmp_path)
    assert diagnostics._check_kind(candidate, plan, "adoption.ci", command, 89) == "ci_failed"
    assert "ci_failed" in diagnostics.GUIDANCE


def test_probes_that_name_locals_fail_a_neutral_rename(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch, SOURCE)
    literal = _probe("return days * 1200", "return days * 1300")
    _rules(tmp_path, None, literal)
    candidate = update(tmp_path)
    settings = rules.settings_for(candidate, "python")
    named = scripts.named(candidate, "python", settings["probe"])
    assert [(row.key, row.field, row.name) for row in named] == [
        ("examples", "current", "days"),
        ("examples", "defect", "days"),
    ]
    assert "challenge.scripts" in scripts.checks_for(candidate, "python")
    notes = rule_review.warnings(candidate, "python", settings)
    assert sum("Fragile probe examples" in note for note in notes) == 1
    rule_runner.execute(candidate, "python", "challenge.scripts")
    _rules(tmp_path, DAY, literal)
    candidate = update(tmp_path)
    rule_runner.execute(candidate, "python", "challenge.examples")
    with pytest.raises(CheckError, match=r"Brittle probe examples \(probe 1\)") as stale:
        rule_runner.execute(candidate, "python", "challenge.scripts")
    assert stale.value.kind == FailureKind.BRITTLE_CHECK
    assert "Stale probe for examples" in str(stale.value)
    assert "current names 'days', defect names 'days'" in str(stale.value)
    assert 'Try current = "return {{id}} * 1200" and defect = "return {{id}} * 1300"' in str(
        stale.value
    )
    assert (tmp_path / "src/rates.py").read_text() == SOURCE
    _rules(tmp_path, DAY, _probe("* 1200", "* 1200 + days"))
    candidate = update(tmp_path)
    rule_runner.execute(candidate, "python", "challenge.examples")
    with pytest.raises(CheckError, match="Brittle probe examples") as wrong:
        rule_runner.execute(candidate, "python", "challenge.scripts")
    assert "defect names 'days'" in str(wrong.value)
    assert "current names" not in str(wrong.value)
    _rules(tmp_path, DAY, _probe("return {{id}} * 1200", "return {{id}} * 1300"))
    candidate = update(tmp_path)
    assert not scripts.named(candidate, "python", rules.settings_for(candidate, "python")["probe"])
    rule_runner.execute(candidate, "python", "challenge.examples")
    rule_runner.execute(candidate, "python", "challenge.scripts")


def test_probes_that_name_locals_earn_credit_only_after_the_rename_trial(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch, SOURCE)
    _rules(tmp_path, DAY, _probe("* 1200", "* 1300 + len('days') - 4"))
    candidate = update(tmp_path)
    names = [*scripts.checks_for(candidate, "python")]
    report: dict[str, object] = {"ok": True}
    reports = {"python": report}

    def open_tasks(ran):
        report.update(plan={"checks": ran, "tests": []}, observed={"checks": {"cases": ran}})
        return progress(candidate, assess(candidate, reports), reports)["actionable"]

    assert "challenge.scripts" in names
    assert "examples" not in open_tasks(names)
    assert "examples" in open_tasks([name for name in names if name != "challenge.scripts"])
    rule_runner.execute(candidate, "python", "challenge.scripts")
