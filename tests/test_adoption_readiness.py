"""A fresh checkout, a neutral rename and a disabled check must not fool local completion."""

import json
import sys
from pathlib import Path

import pytest
from adoption_fixtures import CHECK, GOOD, project, update

from slop_guard.adoption import (
    adapter,
    diagnostics,
    fresh,
    rule_review,
    rule_runner,
    rules,
    scripts,
    trials,
)
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.adoption.progress import progress
from slop_guard.adoption.sequence import _recipe

SCRIPT = [sys.executable, "-I"]
SOURCE = "def fee(minutes):\n    days = minutes // 1440\n    return days * 1200\n"
ORACLE = [
    *GOOD[:-1],
    "import runpy; assert runpy.run_path('src/rates.py')['fee'](1440) == 1200, 'wrong fee'",
]


def _ci(root: Path, argv: list[str], extra: str = "") -> None:
    table = f"\n[python.ci]\nargv = {json.dumps(argv)}\ninstall = {json.dumps(GOOD)}\n"
    (root / rules.MANIFEST).write_text(rules.template(("python",)) + table + extra)


def _start(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.delenv("SLOP_GUARD_CHALLENGE", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)


def _tasks(root: Path, checks: dict[str, list[str]]) -> None:
    rows = "".join(f'"{name}" = {json.dumps(argv)}\n' for name, argv in checks.items())
    (root / adapter.TASKS).write_text("[python]\n[python.checks]\n" + rows)


def test_clean_ci_needs_a_fresh_checkout_and_a_command_that_notices_defects(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    _ci(tmp_path, CHECK)
    candidate = update(tmp_path)
    command = rules.command("python", "ci")
    tasks = (tmp_path / adapter.TASKS).read_text()
    assert f'"adoption.ci" = {json.dumps(command)}' in tasks
    assert 'checks = ["adoption.ci"]' in (tmp_path / "slop-guard.toml").read_text()
    rule_runner.execute(candidate, "python", "ci")
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n"
    (tmp_path / ".gitignore").write_text("dist/\n")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/ready").write_text("built earlier\n")
    built = [*GOOD[:-1], "from pathlib import Path; assert Path('dist/ready').is_file()"]
    _ci(tmp_path, built)
    with pytest.raises(CheckError, match="Clean CI failed") as stale:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert stale.value.kind == FailureKind.FAILED_CONTROL
    _ci(tmp_path, GOOD)
    with pytest.raises(CheckError, match="accepted broken sources") as weak:
        rule_runner.execute(update(tmp_path), "python", "ci")
    assert weak.value.kind == FailureKind.MISSED_DEFECT
    _ci(tmp_path, CHECK)
    monkeypatch.setenv("SLOP_GUARD_CHALLENGE", "ci")
    with pytest.raises(ValueError, match="must not start Slop Guard"):
        rule_runner.execute(update(tmp_path), "python", "ci")


def test_clean_ci_declaration_is_validated_and_install_stays_narrow(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    manifest = tmp_path / rules.MANIFEST
    manifest.write_text(f"[python.ci]\nargv = {json.dumps(CHECK)}\n")
    candidate = update(tmp_path)
    with pytest.raises(ValueError, match="Add install"):
        rule_runner.execute(candidate, "python", "ci")
    for table in (
        "argv = []",
        'argv = "pdm run ci"',
        f"argv = {json.dumps(CHECK)}\ntimeout_s = 0",
        f"argv = {json.dumps(CHECK)}\nsuite = true",
        f"argv = {json.dumps(CHECK)}\ninstall = [[]]",
    ):
        manifest.write_text("[python.ci]\n" + table + "\n")
        with pytest.raises(ValueError, match=r"ci"):
            rules.settings_for(candidate, "python")
    steps = [["yarn", "install", "--frozen-lockfile"], ["yarn", "build"]]
    settings = {"ci": {"argv": ["yarn", "ci"], "install": steps}}
    assert "yarn', 'build" in fresh.advice(settings, "ts")[0]
    assert not fresh.advice({"ci": {"argv": ["yarn", "ci"], "install": steps[0]}}, "ts")
    assert "[python.ci]" in _recipe(candidate, "ci")


def test_only_the_scanner_can_credit_clean_ci(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    _ci(tmp_path, CHECK)
    candidate = update(tmp_path)
    names = [*json.loads(json.dumps(trials.checks_for(candidate, "python")))]
    report: dict[str, object] = {
        "ok": True,
        "plan": {"checks": names, "tests": []},
        "observed": {"checks": {"cases": names}},
    }
    reports = {"python": report}
    rows = {r["id"]: r for r in assess(candidate, reports)}
    assert rows["ci"]["local_control"] == fresh.DETAIL
    assert "ci" not in progress(candidate, list(rows.values()), reports)["pending"]
    _tasks(tmp_path, {"adoption.ci": GOOD, "adoption.ci.negative": GOOD})
    with pytest.raises(ValueError, match=r"Existing adoption\.ci"):
        update(tmp_path)
    (tmp_path / rules.MANIFEST).write_text(rules.template(("python",)))
    forged = update(tmp_path)
    claimed = ["adoption.ci", "adoption.ci.negative"]
    report.update(plan={"checks": claimed, "tests": []}, observed={"checks": {"cases": claimed}})
    rows = {r["id"]: r for r in assess(forged, reports)}
    assert rows["ci"]["state"] == "configured"
    assert not rows["ci"]["local_control"]
    assert "ci" in progress(forged, list(rows.values()), reports)["actionable"]


def test_clean_ci_shares_prepared_installs_and_reports_their_cost(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    _ci(tmp_path, CHECK)
    update(tmp_path)
    tasks = tmp_path / adapter.TASKS
    tasks.write_text(tasks.read_text().replace("[python]\n", "[python]\nreuse_preparation=true\n"))
    plan = {"engine": "python", "reports": ["checks.xml"], "checks": ["adoption.ci"]}
    monkeypatch.setenv("SLOP_GUARD_PLAN", json.dumps(plan))
    monkeypatch.setenv("SLOP_GUARD_EVIDENCE", str(tmp_path))
    adapter.run_checks()
    report = (tmp_path / "checks.xml").read_text()
    assert 'name="prepare.check.adoption.ci"' in report
    assert 'testcase name="adoption.ci"' in report
    candidate = update(tmp_path)
    command = rules.command("python", "ci")
    assert diagnostics._check_kind(candidate, plan, "adoption.ci", command, 82) == "failed_control"
    trial = rules.command("python", "challenge.scripts")
    for code, kind in ((87, "brittle_check"), (88, "disconnected_negative")):
        assert diagnostics._check_kind(candidate, plan, "challenge.scripts", trial, code) == kind
        assert kind in diagnostics.GUIDANCE
    assert diagnostics._check_kind(candidate, plan, "adoption.ci", GOOD, 82) == "check_failed"


def test_scripts_that_quote_local_names_fail_a_neutral_rename(tmp_path, monkeypatch, capsys):
    _start(tmp_path, monkeypatch)
    (tmp_path / "src/rates.py").write_text(SOURCE)
    mutate = tmp_path / "verification/mutate.py"
    mutate.write_text(
        "from pathlib import Path\n"
        "assert 'days * 1200' in Path('src/rates.py').read_text(), 'mutation target missing'\n"
    )
    _tasks(tmp_path, {"adoption.mutation": [*SCRIPT, "verification/mutate.py"]})
    candidate = update(tmp_path)
    checks = trials.checks_for(candidate, "python")
    found = scripts.findings(candidate, "python", checks)
    assert [(q.script, q.name, q.literal) for q in found] == [
        ("verification/mutate.py", "days", "days * 1200")
    ]
    assert "challenge.scripts" in checks
    settings = rules.settings_for(candidate, "python")
    notes = rule_review.warnings(candidate, "python", settings)
    assert any("Fragile script verification/mutate.py" in note for note in notes)
    rule_runner.execute(candidate, "python", "challenge.scripts")
    _ci(tmp_path, ORACLE)
    candidate = update(tmp_path)
    settings = rules.settings_for(candidate, "python")
    assert not any("Fragile" in n for n in rule_review.warnings(candidate, "python", settings))
    with pytest.raises(CheckError, match=r"Brittle check adoption\.mutation") as brittle:
        rule_runner.execute(candidate, "python", "challenge.scripts")
    assert brittle.value.kind == FailureKind.BRITTLE_CHECK
    assert "'days * 1200'" in str(brittle.value)
    assert (tmp_path / "src/rates.py").read_text() == SOURCE
    named = [*GOOD[:-1], ORACLE[-1] + "; assert 'days = ' in open('src/rates.py').read()"]
    _ci(tmp_path, named)
    capsys.readouterr()
    rule_runner.execute(update(tmp_path), "python", "challenge.scripts")
    assert "Rename trial inconclusive" in capsys.readouterr().out
    _ci(tmp_path, ORACLE)
    mutate.write_text(
        "import re\nfrom pathlib import Path\n"
        "text = Path('src/rates.py').read_text()\n"
        "match = re.search(r'(\\w+) \\* 1200', text)\n"
        "assert match and match[0] in text, 'mutation target missing'\n"
    )
    candidate = update(tmp_path)
    assert not scripts.findings(candidate, "python", trials.checks_for(candidate, "python"))
    rule_runner.execute(candidate, "python", "challenge.scripts")


def test_local_names_come_from_function_bodies_only():
    python = "LIMIT = 3\n\n\ndef fee(minutes, member=False):\n    days = minutes // 1440\n"
    assert scripts.local_names("python", python + "    global LIMIT\n    LIMIT = days\n") == {
        "days"
    }
    assert scripts.local_names("python", "def broken(:\n") == set()
    ts = (
        "export const CAP = 1200\n"
        "export function fee(minutes: number, member = false): number {\n"
        "  const billable = Math.max(0, minutes - 15)\n"
        "  let days: number = Math.floor(billable / 1440)\n"
        "  return days * CAP\n}\n"
    )
    assert scripts.local_names("ts", ts) == {"billable", "days"}
    quoted = scripts._quoted("x = ['days * CAP', 'billable', 'minutes - 15']", ts, {"days"})
    assert quoted == {"days": "days * CAP"}


def test_negative_checks_must_fail_when_their_positive_check_is_disabled(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    folder = tmp_path / "verification/adoption"
    folder.mkdir()
    (tmp_path / "verification/lib").mkdir()
    (folder / "performance.py").write_text(
        "def within(elapsed, budget=200):\n    assert elapsed < budget, 'budget exceeded'\n\n\n"
        "within(10)\n"
    )
    toy = "try:\n    assert 250 < 200, 'budget exceeded'\nexcept AssertionError:\n    pass\n"
    (folder / "performance.negative.py").write_text(toy)
    pair = {
        "adoption.performance": [*SCRIPT, "verification/adoption/performance.py"],
        "adoption.performance.negative": [*SCRIPT, "verification/adoption/performance.negative.py"],
    }
    _tasks(tmp_path, pair)
    candidate = update(tmp_path)
    assert "challenge.scripts" in trials.checks_for(candidate, "python")
    with pytest.raises(CheckError, match=r"performance\.py does nothing") as toy_error:
        rule_runner.execute(candidate, "python", "challenge.scripts")
    assert toy_error.value.kind == FailureKind.DISCONNECTED_NEGATIVE
    assert (folder / "performance.py").read_text().startswith("def within")
    (folder / "performance.negative.py").write_text(
        "import runpy\n"
        "within = runpy.run_path('verification/adoption/performance.py')['within']\n"
        "try:\n    within(250)\nexcept AssertionError as error:\n"
        "    assert 'budget exceeded' in str(error)\nelse:\n    raise SystemExit('accepted')\n"
    )
    rule_runner.execute(update(tmp_path), "python", "challenge.scripts")
    (tmp_path / "verification/lib/budget_rule.py").write_text(
        "def within(elapsed, budget=200):\n    assert elapsed < budget, 'budget exceeded'\n"
    )
    shared = "import runpy\nwithin = runpy.run_path('verification/lib/budget_rule.py')['within']\n"
    (folder / "performance.py").write_text(shared + "within(10)\n")
    (folder / "performance.negative.py").write_text(
        shared + "try:\n    within(250)\nexcept AssertionError:\n    pass\n"
        "else:\n    raise SystemExit('accepted')\n"
    )
    rule_runner.execute(update(tmp_path), "python", "challenge.scripts")


def test_a_pair_that_reads_ignored_build_output_fails_in_a_clean_checkout(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    folder = tmp_path / "verification/adoption"
    folder.mkdir()
    (tmp_path / ".gitignore").write_text("dist/\n")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/rates.txt").write_text("42\n")
    read = "from pathlib import Path\nbuilt = Path('dist/rates.txt').read_text().strip()\n"
    (folder / "library.py").write_text(read + "assert built == '42', 'wrong build'\n")
    (folder / "library.negative.py").write_text(
        read + "import runpy\nrunpy.run_path('verification/adoption/library.py')\n"
    )
    pair = {
        "adoption.library": [*SCRIPT, "verification/adoption/library.py"],
        "adoption.library.negative": [*SCRIPT, "verification/adoption/library.negative.py"],
    }
    _tasks(tmp_path, pair)
    candidate = update(tmp_path)
    for name, argv in pair.items():
        assert trials.passes(tmp_path, argv), name
    with pytest.raises(CheckError, match=r"clean checkout\. adoption\.library \[") as missing:
        rule_runner.execute(candidate, "python", "challenge.scripts")
    assert missing.value.kind == FailureKind.FAILED_CONTROL
    assert "dist/rates.txt" in str(missing.value)
    assert (tmp_path / "dist/rates.txt").read_text() == "42\n"
    absent = str(tmp_path / "tools/absent-check")
    _tasks(tmp_path, {**pair, "adoption.library": [absent]})
    with pytest.raises(CheckError, match="No such file") as unstartable:
        rule_runner.execute(update(tmp_path), "python", "challenge.scripts")
    assert unstartable.value.kind == FailureKind.FAILED_CONTROL


def test_a_negative_for_a_plain_command_cannot_pass_without_the_project(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    folder = tmp_path / "verification/adoption"
    folder.mkdir()
    negative = folder / "format.negative.py"
    negative.write_text("assert 'a=  1' != 'a = 1'\n")
    _tasks(
        tmp_path,
        {
            "adoption.format": GOOD,
            "adoption.format.negative": [*SCRIPT, "verification/adoption/format.negative.py"],
        },
    )
    with pytest.raises(CheckError, match="empty directory") as isolated:
        rule_runner.execute(update(tmp_path), "python", "challenge.scripts")
    assert isolated.value.kind == FailureKind.DISCONNECTED_NEGATIVE
    negative.write_text(
        "from pathlib import Path\nassert 'PRICE = 42' in Path('src/rates.py').read_text()\n"
    )
    rule_runner.execute(update(tmp_path), "python", "challenge.scripts")
    _tasks(tmp_path, {"adoption.format": GOOD, "adoption.format.negative": GOOD})
    assert not trials.pairs(update(tmp_path), trials.checks_for(update(tmp_path), "python"))


def test_script_pairs_earn_credit_only_after_the_scanner_trial(tmp_path, monkeypatch):
    _start(tmp_path, monkeypatch)
    folder = tmp_path / "verification/adoption"
    folder.mkdir()
    (folder / "performance.py").write_text(
        "def within(elapsed):\n    assert elapsed < 200, 'budget exceeded'\n\n\nwithin(10)\n"
    )
    (folder / "performance.negative.py").write_text(
        "import runpy\n"
        "within = runpy.run_path('verification/adoption/performance.py')['within']\n"
        "try:\n    within(250)\nexcept AssertionError:\n    pass\n"
        "else:\n    raise SystemExit('accepted')\n"
    )
    pair = {
        "adoption.performance": [*SCRIPT, "verification/adoption/performance.py"],
        "adoption.performance.negative": [*SCRIPT, "verification/adoption/performance.negative.py"],
    }
    _tasks(tmp_path, pair)
    candidate = update(tmp_path)
    names = [*trials.checks_for(candidate, "python")]
    report: dict[str, object] = {"ok": True}
    reports = {"python": report}

    def open_tasks(found, ran):
        report.update(plan={"checks": ran, "tests": []}, observed={"checks": {"cases": ran}})
        return progress(found, assess(found, reports), reports)["actionable"]

    assert "challenge.scripts" in names
    assert "performance" not in open_tasks(candidate, names)
    skipped = [name for name in names if name != "challenge.scripts"]
    assert "performance" in open_tasks(candidate, skipped)
    tasks = tmp_path / adapter.TASKS
    lines = tasks.read_text().splitlines(keepends=True)
    tasks.write_text("".join(line for line in lines if "challenge.scripts" not in line))
    policy = tmp_path / POLICY
    blocks = policy.read_text().split("[[python-verification.areas]]")
    policy.write_text(
        "[[python-verification.areas]]".join(b for b in blocks if "challenge.scripts" not in b)
    )
    stripped = inspect_project(tmp_path)
    assert "challenge.scripts" not in trials.checks_for(stripped, "python")
    assert "performance" in open_tasks(stripped, skipped)
