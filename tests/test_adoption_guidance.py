"""Keep static advice separate from command-specific requirements."""

import json
import runpy
import sys
import xml.etree.ElementTree as ET

import pytest
from adoption_fixtures import PROBE, project

from slop_guard.adoption import (
    adapter,
    boundaries,
    challenges,
    deadlines,
    layers,
    performance,
    rule_review,
    rules,
    runtime,
    workloads,
)
from slop_guard.adoption.cli import main
from slop_guard.adoption.inventory import inspect_project


def test_replace_examples_before_adding_boundary_tests(tmp_path, capsys, monkeypatch):
    candidate = project(tmp_path)
    src = tmp_path / "src/rates.py"
    src.write_text(
        "def cost(x):\n    if x < -2 or x > 10: raise ValueError\n"
        "    if x == 0: raise ValueError\n"
        "def price(x):\n    if not -1 <= x <= 5: raise ValueError\n"
        "def valid(x):\n    if x < 2 or x > 3: return False\n"
    )
    tests = tmp_path / "tests/test_rates.py"
    tests.write_text("price(-1)\nprice(x=5)\napi.cost(-2)\nfactory()(1)\ncost(x=y)\n")
    assert main(["next", str(tmp_path), "--json"]) == 0
    (hint,) = json.loads(capsys.readouterr().out)["warnings"]
    assert "cost" in hint
    assert "Review 10." in hint
    tests.write_text("cost(10)\nprice(-1)\nprice(5)\n")
    assert "Review -2." in boundaries.advice(candidate, "python")[0]
    src.write_text("def broken(")
    assert not boundaries.advice(candidate, "python")
    (tmp_path / "src/a.ts").write_text(
        "export function size(x: number) {\n  if (x < 1 || x > 9) throw Error();\n}\n"
    )
    (tmp_path / "tests/a.test.ts").write_text("size(1);")
    mixed = inspect_project(tmp_path)
    assert "Review 9." in boundaries.advice(mixed, "ts")[0]
    monkeypatch.setattr(boundaries, "MAX_BYTES", 1)
    assert not boundaries.advice(mixed, "ts")


def test_only_a_linked_command_can_block_a_deadline(tmp_path):
    candidate = project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    old = """
[python.checks]
performance = ["check"]
[[python.probe]]
capability = "performance"
slow_ms = 4900
defect_ms = 5100
failure = "startup exceeded"
[[python.terminal]]
argv = ["cli", "quote"]
output = "ok"
timeout_ms = 2000
[[python.probe]]
capability = "terminal"
source = "src/rates.py"
current = "42"
defect = "43"
failure = "wrong price"
"""
    manifest.write_text(old)
    assert "Possible deadline conflict" in performance.recommendations(candidate, "python")[0]
    linked = old.replace("slow_ms", 'argv = ["cli", "quote"]\nbudget_ms = 5000\nslow_ms')
    for bad in [linked, linked.replace("timeout_ms = 2000", ""), linked.replace("5000", "4899")]:
        manifest.write_text(bad)
        with pytest.raises(ValueError, match="budget_ms"):
            rules.settings_for(candidate, "python")
    manifest.write_text(linked.replace("quote", "help", 1))
    notes = performance.recommendations(candidate, "python")
    assert "executable match" in notes[0]
    assert (
        performance.pending(candidate, {"python": {"performance": {"unavailable": True}}}) == notes
    )
    assert not performance.pending(candidate, {"python": {"performance": {"advice": notes}}})
    for good in [
        linked.replace("2000", "5500"),
        linked.replace('["cli", "quote"]', '["other", "quote"]', 1),
        old.replace("2000", "6000"),
    ]:
        manifest.write_text(good)
        rules.settings_for(candidate, "python")
        assert not performance.recommendations(candidate, "python")


def test_runtime_dispatch_preserves_interpreter_arguments_and_status(monkeypatch):
    seen = []
    monkeypatch.setattr(
        runtime.consumer, "check_installed", lambda python: seen.append((python, sys.argv[1:]))
    )
    monkeypatch.setattr(runtime.local, "run_local", lambda: 82)
    monkeypatch.setattr(runtime.adapter, "run_checks", lambda: seen.append("runner"))
    for task, code in [("installed", 0), ("runner", 0)]:
        monkeypatch.setattr(sys, "argv", ["guard", task, "/app/python", "spec"])
        assert runtime.main() == code
    assert seen == [("/app/python", ["spec"]), "runner"]
    monkeypatch.setattr(sys, "argv", ["guard", "local", "/app/python"])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(runtime.__file__, run_name="__main__")
    assert stopped.value.code == 82
    monkeypatch.setattr(sys, "argv", ["guard", "unknown", "/app/python"])
    with pytest.raises(ValueError, match="Unknown"):
        runtime.main()


def test_review_retains_distinct_oracles_and_actual_suite_misses(tmp_path, monkeypatch):
    candidate = project(tmp_path)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\ncli="rates:main"')
    (tmp_path / "tests/test_rates.py").write_text(
        "from rates import cost as fee\ndef test_price():\n"
        "    answer = fee(1, rush=True)\n    assert answer == 5\n"
        "    fee(2)\n    assert fee(3) == unknown\n"
    )
    (tmp_path / "coverage.info").write_text(
        "SF:src/rates.py\nDA:1,1\nDA:8,0\nend_of_record\nSF:src/unrelated.py\nDA:2,0\n"
    )
    root = ET.Element("testsuite")
    adapter._suite_lines(tmp_path, ET.SubElement(root, "properties"))
    args = {
        "module": "rates",
        "function": "cost",
        "args": [1],
        "kwargs": {"rush": True},
        "expected": 5,
    }
    settings = {
        "api": [args, {**args, "expected": 6}, {**args, "args": [2], "kwargs": {}}],
        "cli": [{"command": "cli", "args": ["1"], "stdout": "ok"}],
        "terminal": [
            {"argv": ["uv", "run", "--locked", "cli", "1"]},
            {"argv": ["cli", "1"], "exit": 2},
        ],
    }
    checks = ["contract.live", "adoption.terminal"]
    item = {"ok": True, "observed": {"checks": {"cases": checks}}, "plan": {"checks": checks}}
    review = layers.review(candidate, settings, item, ET.tostring(root, encoding="unicode"))
    assert review["suite_cli_misses"] == {"src/rates.py": [8]}
    assert review["cli"][0]["terminal_cases"] == [1]
    assert review["cli"][0]["terminal_verified"]
    assert [row["direct_assertions"] for row in review["api"]] == [
        ["tests/test_rates.py::test_price"],
        [],
        [],
    ]
    assert not review["api"][0]["installed_verified"]
    assert "LCOV missed" in layers.advice(review)[0]


def test_follow_managed_positive_checks_but_keep_independent_challenges(tmp_path):
    project(tmp_path)
    (tmp_path / "verification/run.py").write_text(
        "subprocess.run([sys.executable, '-I', str(root / 'verification' / 'mutate.py'), log])"
    )
    (tmp_path / "verification/mutate.py").touch()
    checks = {
        "adoption.examples": rules.command("python", "examples"),
        "challenge.examples": ["pytest"],
        "adoption.examples.negative": ["pytest"],
        "adoption.mutation": ["python", "verification/run.py"],
    }
    plan = {"checks": list(checks), "reports": ["mutation.txt"], "engine": "python"}
    tasks = {
        "suite": ["uv", "run", "--locked", "python", "-m", "pytest", "--cov"],
        "checks": checks,
        "reports": {"mutation.txt": ["python", "-I", "verification/mutate.py"]},
    }
    settings = {"checks": {"examples": ["pytest", "-q", "tests/test_rates.py"]}}
    rows = workloads.review(inspect_project(tmp_path), plan, tasks, settings, {"suite": 4})
    assert [r["phases"] for r in rows] == [
        ["suite", "check.adoption.examples"],
        ["report.mutation.txt", "check.adoption.mutation"],
    ]
    assert rows[0]["seconds"] == [4, None]
    assert "independent assertions" in workloads.advice(rows)[0]
    tasks["suite"] = ["pnpm", "exec", "vitest", "run", "other.test.ts"]
    checks["other"] = ["uv", "run", "--locked", "pytest", "-q", "tests/test_rates.py"]
    plan["checks"] = list(checks)
    repeated = workloads.review(inspect_project(tmp_path), plan, tasks, settings, {"suite": 4})
    assert [r["reason"] for r in repeated] == [
        "shared report script verification/mutate.py",
        "same positive command",
    ]


def test_inferred_deadlines_require_a_matching_script_or_command(tmp_path):
    project(tmp_path)
    startup = tmp_path / "verification/start"
    body = (
        "command = Path('.venv/bin/cli')\nsubprocess.run([str(command), '501'])\n"
        "elapsed = time.monotonic() - start\nif elapsed > 2: raise SystemExit(1)"
    )
    startup.write_text(body)
    terminal = tmp_path / "verification/term"
    terminal.write_text("command=Path('cli').resolve()\ndeadline=time.monotonic()+1.9")
    checks = {
        "performance": ["python", "verification/start"],
        "terminal": ["python", "verification/term"],
    }
    candidate = inspect_project(tmp_path)
    rows = deadlines.compare(candidate, {"checks": checks})
    assert rows[0]["headroom_ms"] == -100
    assert "script" in deadlines.advice(rows)[0]
    startup.write_text(
        body.replace("2:", "2000:").replace(
            "time.monotonic() - start", "(time.monotonic() - start) * 1000"
        )
    )
    assert deadlines.compare(candidate, {"checks": checks}) == rows
    startup.write_text(
        "budget_ns = 2_000_000_000\n"
        + body.replace("monotonic()", "monotonic_ns()").replace(
            "elapsed > 2:", "(elapsed if sample is None else sample * 1_000_000) > budget_ns:"
        )
    )
    assert deadlines.compare(candidate, {"checks": checks}) == rows
    for text in (
        "subprocess.run([unknown])",
        "subprocess.run(['other'])",
        body.replace("elapsed >", "other >"),
        "def invalid(",
    ):
        startup.write_text(text)
        assert not deadlines.compare(candidate, {"checks": checks})
    terminal.write_text("command='cli'")
    assert not deadlines.compare(candidate, {"checks": checks})
    settings = {"terminal": [{"argv": ["node", "other.js"]}, {"argv": ["python", "-m", "other"]}]}
    for args in [["node", "quoted.js"], ["python", "-m", "rates"], ["python", "-c", "run"]]:
        settings["probe"] = [{"argv": args, "budget_ms": 5000, "slow_ms": 4900}]
        assert not deadlines.compare(candidate, settings)


def test_warn_about_rounding_in_custom_timers(tmp_path):
    project(tmp_path)
    path = tmp_path / "verification/start.py"
    settings = {"checks": {"performance": ["python", "verification/start.py"]}}
    for code, warning in [
        ("elapsed = int((time.monotonic() - start) * 1000)", True),
        ("elapsed = time.monotonic_ns() - start", False),
    ]:
        path.write_text(code)
        assert bool(deadlines.precision_advice(inspect_project(tmp_path), settings)) is warning


def test_project_rules_need_distinct_reasons_and_current_evidence(tmp_path):
    candidate = project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    row = '{source="src/rates.py", evidence="PRICE", reason="Prevent importing the reporting UI"}'
    manifest.write_text(f"[python.rationale]\ncomposition={row}\ncustom-rules={row}")
    assert len(rule_review.pending(candidate)) == 2
    for old, new, issue in [
        ("PRICE", "COST", "Stale"),
        ("src/rates.py", rules.MANIFEST, "outside verification"),
        ("Prevent importing the reporting UI", "TODO", "specific failure"),
    ]:
        manifest.write_text("[python.rationale]\ncomposition=" + row.replace(old, new))
        assert issue in str(rule_review.pending(candidate)["composition"])
    for entry in ("types={}", "custom-rules=false"):
        manifest.write_text("[python.rationale]\n" + entry)
        with pytest.raises(ValueError, match="rationale"):
            rules.settings_for(candidate, "python")


def test_generic_failures_are_advisory_and_located(tmp_path):
    project(tmp_path)
    (tmp_path / rules.MANIFEST).write_text(PROBE.replace("wrong price", "ASSERT!") + PROBE)
    (tmp_path / "verification/regressions.toml").write_text(
        '[[case]]\ntest="tests/test_rates.py::test_rate"\nfailure="AssertionError"'
    )
    warnings = performance.recommendations(inspect_project(tmp_path), "python")
    flagged = [w for w in warnings if "Generic failure" in w]
    assert len(flagged) == 2
    assert "examples" in flagged[0]
    assert "test_rate" in flagged[1]


def test_pytest_traceback_source_is_not_the_diagnostic(tmp_path):
    output = (
        "==== FAILURES ====\n"
        '>   assert quote(1) == 350, "wrong base price"\n'
        "\x1b[31mE   AssertionError: 123\x1b[0m"
    )
    cmd = [sys.executable, "-I", "-c", f"print({output!r}); raise SystemExit(1)"]
    trial = challenges.Trial(tmp_path, "python", "properties", cmd)
    with pytest.raises(ValueError, match="expected a rejection"):
        trial.run("wrong base price")
    trial.run("AssertionError: 123")


def test_terminal_observations_are_advisory_and_scoped_to_the_automatic_case(tmp_path):
    candidate = project(tmp_path)
    automatic = {"argv": ["cli"], "budget_ms": 5000, "probe_delay_ms": 4600}
    settings = {"terminal": [automatic, {"argv": ["cli", "--help"], "timeout_ms": 5700}]}
    raw = """<testsuite><properties>
        <property name="adoption.terminal.overhead_ms" value="43"/>
        <property name="challenge.terminal.overhead_ms" value="50"/>
    </properties></testsuite>"""
    first, second = deadlines.compare(candidate, settings, raw)
    assert first["timeout_ms"] == 5379
    assert first["challenge_timeout_ms"] == 5400
    assert second["timeout_ms"] == 5700
    assert "automatic" not in second
    assert deadlines.compare(candidate, settings)[0]["overhead_ms"] is None
    assert "timeout_ms" not in automatic
