"""Probe edits, constant trials and script scans stay exact on awkward sources."""

import ast
import re

import pytest

from slop_guard.adoption import constants, fragments, rule_review, rules, scripts
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.local import CheckError, FailureKind

SOURCE = "def fee(minutes):\n    days = minutes // 1440\n    return days * 1200\n"
PROBE = {
    "capability": "examples",
    "source": "src/rates.py",
    "current": "return days * 1200",
    "defect": "return days * 1300",
    "failure": "wrong fee",
}
CAPTURE = re.escape("Capture {{id}} in current before using it")
SINGLE = re.escape("Use one {{id}} with fixed surrounding text")


def _candidate(root, source=SOURCE):
    (root / "src").mkdir()
    (root / "src/rates.py").write_text(source)
    return inspect_project(root)


def test_identifier_capture_needs_one_placeholder_with_fixed_text():
    fragments.validate({"current": "return days * 1200", "defect": "return days * 1300"})
    with pytest.raises(ValueError, match=CAPTURE):
        fragments.validate({"current": "return days", "defect": "return {{id}} + 1"})
    with pytest.raises(ValueError, match=CAPTURE):
        fragments.validate({"current": "sleep(0)", "slow": "sleep({{id}})"})
    for current in ("{{id}} + {{id}}", "{{id}}", "  {{id}}\n"):
        with pytest.raises(ValueError, match=SINGLE):
            fragments.validate({"current": current})
    with pytest.raises(ValueError, match="Keep lock edits literal"):
        fragments.validate({"current": "requests>={{id}}", "capability": "supply"})


def test_a_resolved_probe_must_still_change_the_source():
    case = {
        "source": "src/rates.py",
        "current": "return {{id}} * 1200",
        "defect": "return days * 1200",
    }
    with pytest.raises(ValueError, match="The resolved probe must make a distinct change"):
        fragments.resolve(SOURCE, case)
    distinct = {**case, "defect": "return {{id}} * 1300"}
    assert fragments.resolve(SOURCE, distinct) == {
        "source": "src/rates.py",
        "current": "return days * 1200",
        "defect": "return days * 1300",
    }


def test_advice_captures_the_operand_of_a_short_assignment():
    text = "def quote(d):\n    fee = d*2\n    return fee\n"
    case = {**PROBE, "current": "fee = d*2", "defect": "fee = d*3", "failure": "wrong fee"}
    hint = fragments.advice(text, case, "verification/guard-rules.toml")
    assert hint == (
        "Fragile probe examples in verification/guard-rules.toml depends on 'd' in "
        'src/rates.py. Try current = "fee = {{id}}*2" and defect = "fee = {{id}}*3". '
        "They produce the same edit here. Recheck the intended failure after a rename."
    )


def test_advice_warns_when_the_expected_diagnostic_names_the_same_identifier():
    hint = fragments.advice(SOURCE, {**PROBE, "failure": "days must not be negative"}, "rules")
    assert 'Try current = "return {{id}} * 1200" and defect = "return {{id}} * 1300".' in hint
    assert hint.endswith(
        "The expected diagnostic also names this identifier. Use a stable specific part."
    )
    assert "expected diagnostic" not in fragments.advice(SOURCE, PROBE, "rules")


@pytest.mark.parametrize(
    "change",
    [
        {"defect": "return days * 1200"},
        {"slow": "return days * 1200 + 0"},
        {"defect": "return {{id}} * 1300"},
        {"current": "return days * 1200\n"},
        {"capability": "supply"},
        {"current": "return weeks * 1200"},
        {"defect": 1300},
        {"current": "return days * 1200 " + "+ 0 " * 60},
    ],
)
def test_advice_is_silent_for_edits_it_cannot_restate_exactly(change):
    assert fragments.advice(SOURCE, {**PROBE, **change}, "rules") == ""


def test_advice_is_silent_without_one_plain_identifier_to_capture():
    numbered = {**PROBE, "current": "1 = on", "defect": "1 = off"}
    assert fragments.advice("1 = on\n", numbered, "rules") == ""
    twice = "def fee(minutes):\n    days = minutes // 1440\n    return days * 1200 + days\n"
    repeated = {
        **PROBE,
        "current": "return days * 1200 + days",
        "defect": "return days * 1300 + days",
    }
    assert fragments.advice(twice, repeated, "rules") == ""
    assert fragments.advice(SOURCE, {**PROBE, "defect": "return 1300"}, "rules") == ""


def test_advice_is_silent_when_the_shorter_expression_is_ambiguous():
    case = {**PROBE, "current": "total = minutes // 1440", "defect": "total = minutes // 1441"}
    unique = "total = minutes // 1440\n"
    assert 'Try current = "minutes // 1440" and defect = "minutes // 1441".' in fragments.advice(
        unique, case, "rules"
    )
    shared = unique + "spare = (minutes // 1440) + 1\n"
    assert fragments.advice(shared, case, "rules") == ""


def test_constants_are_skipped_when_their_text_cannot_be_located(monkeypatch):
    found = constants.found("a.py", "A = 1\rB = 2\n")
    assert [(row.old, row.new, row.start) for row in found] == [("1", ("2", "0"), 4)]
    assert constants.found("a.ts", "const mask = 0x_ + 3\n") == [
        constants.Constant("a.ts", 19, 20, "3", ("4", "2"))
    ]
    unplaced = ast.Module(body=[ast.Expr(ast.Constant(5))], type_ignores=[])
    with monkeypatch.context() as patch:
        patch.setattr(ast, "parse", lambda _text: unplaced)
        rows = constants.found("a.py", "5\n")
    assert rows == []


def test_collect_reads_only_small_utf8_sources_with_known_suffixes(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/rates.py").write_text("PRICE = 42\n")
    (tmp_path / "src/notes.txt").write_text("LIMIT = 7\n")
    (tmp_path / "src/latin.py").write_bytes(b"LIMIT = 7  \xff\n")
    (tmp_path / "src/large.py").write_text("LIMIT = 7\n" + " " * constants.MAX_SOURCE)
    names = [f"src/{name}" for name in ("rates.py", "notes.txt", "latin.py", "large.py", "gone.py")]
    rows, texts = constants.collect(tmp_path, names)
    assert rows == [constants.Constant("src/rates.py", 8, 10, "42", ("43", "41"))]
    assert texts == {"src/rates.py": "PRICE = 42\n"}


def test_a_surviving_constant_on_a_long_line_is_reported_with_a_short_excerpt(tmp_path, capsys):
    (tmp_path / "src").mkdir()
    path = tmp_path / "src/rates.py"
    padding = ", ".join(f"'zone{index:02d}'" for index in range(20))
    text = f"ZONES = [{padding}]; CAP = 900; NAMES = [{padding}]\n"
    path.write_text(text)
    seen = []

    def accepts(root) -> bool:
        seen.append((root / "src/rates.py").read_text())
        return False

    case = {"argv": ["make", "ci"]}
    with pytest.raises(CheckError, match="accepted changed constants") as weak:
        constants.run([tmp_path], "python", ["src/rates.py"], case, accepts)
    assert weak.value.kind == FailureKind.MISSED_DEFECT
    assert seen == [text.replace("CAP = 900", f"CAP = {cap}") for cap in (901, 899)]
    assert (
        "src/rates.py:1 900 to 901 at \"', 'zone17', 'zone18', 'zone19']; CAP = [900]; "
        "NAMES = ['zone00', 'zone01', 'zone02',\"; src/rates.py:1 900 to 899 at "
    ) in str(weak.value)
    assert "'zone16'" not in str(weak.value)
    assert "'zone03'" not in str(weak.value)
    assert "['make', 'ci'] still passed after 2 of 2 single changes" in str(weak.value)
    assert path.read_text() == text
    assert "CI rejected 0 of 2 single changes, up and down by one" in capsys.readouterr().out


def test_the_constant_trial_stops_at_its_time_budget_and_restores_sources(
    tmp_path, monkeypatch, capsys
):
    (tmp_path / "src").mkdir()
    path = tmp_path / "src/rates.py"
    path.write_text("LOW = 3\nHIGH = 9\n")
    before = int(path.stat().st_mtime)
    monkeypatch.setattr(constants, "BUDGET", -1)
    case = {"argv": ["ci"]}
    assert constants.run([tmp_path], "python", ["src/rates.py"], case, lambda _: True) == ""
    assert "CI rejected 1 of 1 single changes" in capsys.readouterr().out
    assert path.read_text() == "LOW = 3\nHIGH = 9\n"
    assert int(path.stat().st_mtime) == before + 2


def test_script_text_is_empty_for_missing_oversized_linked_and_binary_files(tmp_path):
    candidate = _candidate(tmp_path)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/large.py").write_text(" " * (scripts.MAX_SCRIPT + 1))
    (tmp_path / "scripts/binary.py").write_bytes(b"\xff\xfe")
    (tmp_path / "scripts/link.py").symlink_to(tmp_path / "src/rates.py")
    assert scripts.text_of(candidate, "src/rates.py") == SOURCE
    for name in ("large.py", "binary.py", "link.py", "absent.py"):
        assert scripts.text_of(candidate, f"scripts/{name}") == ""
    assert scripts.files(candidate, "python src/rates.py") == []
    assert scripts.files(candidate, ["python", "./src/rates.py", 7]) == ["src/rates.py"]


def test_quoted_local_findings_are_capped(tmp_path):
    names = [f"rate{index:02d}" for index in range(scripts.MAX_FINDINGS)]
    body = "".join(f"    {name} = {index}\n" for index, name in enumerate(names))
    candidate = _candidate(tmp_path, "def table():\n" + body)
    (tmp_path / "src/zones.py").write_text("def zone():\n    inner = 3\n    return inner\n")
    (tmp_path / "scripts").mkdir()
    quotes = [f"{name} = {index}" for index, name in enumerate(names)]
    (tmp_path / "scripts/check.py").write_text(f"EDITS = {[*quotes, 'inner = 3']!r}\n")
    rows = scripts.findings(inspect_project(tmp_path), "python", {})
    assert candidate.files == {"src/rates.py"}
    assert len(rows) == scripts.MAX_FINDINGS
    assert {row.source for row in rows} == {"src/rates.py"}
    assert rows[0] == scripts.Quote("scripts/check.py", "src/rates.py", "rate00", "rate00 = 0")


def test_probe_advice_names_each_fragile_probe_once(tmp_path):
    candidate = _candidate(tmp_path)
    stable = {**PROBE, "current": "* 1200", "defect": "* 1300"}
    named = scripts.named(candidate, "python", [PROBE, stable, {**PROBE, "source": "src/gone.py"}])
    assert [(row.index, row.field, row.name) for row in named] == [
        (0, "current", "days"),
        (0, "defect", "days"),
    ]
    assert scripts.probe_advice([]) == []
    (note,) = scripts.probe_advice(named)
    assert note.startswith(
        "Fragile probe examples in verification/guard-rules.toml names local 'days' from "
        "src/rates.py in current and defect. A rename leaves it stale"
    )


def test_probe_warnings_survive_a_source_that_can_no_longer_be_read(tmp_path):
    candidate = _candidate(tmp_path)
    settings = {"probe": [PROBE]}
    (hint,) = rule_review.warnings(candidate, "python", settings)
    assert hint.startswith("Fragile probe examples in verification/guard-rules.toml depends on")
    (tmp_path / "src/rates.py").unlink()
    assert rule_review.warnings(candidate, "python", settings) == []
    (tmp_path / "src/real.py").write_text(SOURCE)
    (tmp_path / "src/rates.py").symlink_to(tmp_path / "src/real.py")
    assert rule_review.warnings(candidate, "python", settings) == []


def test_a_supply_probe_must_edit_the_dependency_manifest(tmp_path):
    candidate = _candidate(tmp_path)
    (tmp_path / "verification").mkdir()
    probe = (
        '[python.checks]\nsupply = ["uv", "lock", "--check"]\n\n[[python.probe]]\n'
        'capability = "supply"\nsource = "src/rates.py"\ncurrent = "1200"\n'
        'defect = "1300"\nfailure = "needs to be updated"\n'
    )
    (tmp_path / rules.MANIFEST).write_text(probe)
    candidate = inspect_project(tmp_path)
    with pytest.raises(ValueError, match=r"Change a dependency in pyproject\.toml and require"):
        rules.settings_for(candidate, "python")
    (tmp_path / rules.MANIFEST).write_text(probe.replace("src/rates.py", "pyproject.toml"))
    assert rules.settings_for(candidate, "python")["probe"][0]["source"] == "pyproject.toml"
