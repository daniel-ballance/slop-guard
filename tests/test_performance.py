"""Timings stay advisory, even when history is missing or damaged."""

import hashlib
import json

import pytest

from slop_guard.adoption import (
    automation,
    budgets,
    deadlines,
    diagnostics,
    performance,
    rules,
    trends,
)
from slop_guard.adoption.footprint import footprint
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.replay import _git
from slop_guard.git import GitTrustError


def test_budget_uses_only_comparable_runs_and_valid_times(tmp_path, monkeypatch):
    plan = {"engine": "python", "areas": {"orders": ["orders.py"]}}
    assert trends.trends(tmp_path, plan, {}, record=False)["unavailable"]
    _git(tmp_path, "init")
    normal: dict[str, float] = {"runner": 20, "suite": 1}
    slow: dict[str, float] = {"runner": 25, "suite": 3}
    for _ in range(10):
        assert not trends.trends(tmp_path, plan, normal, record=True)["phases"]
    assert not trends.trends(tmp_path, {**plan, "profile": "nightly"}, slow, record=False)["phases"]
    result = trends.trends(tmp_path, plan, slow, record=False)
    assert result["phases"]["runner"]["warning"]
    assert "5.00s longer" in performance._advice({}, [], result)[0]
    assert not result["phases"]["suite"]["warning"]
    assert trends.trends(tmp_path, plan, normal, record=True)["previous_runs"] == 10
    noisy = [{"suite": t} for t in [2, 6] * 5]
    assert not trends.compare({"suite": 9}, noisy)["suite"]["warning"]
    for bad in (None, True, -1, "nan", "inf", "unknown", 10**400):
        assert trends.seconds(bad) is None
    path = next((tmp_path / ".git").glob("slop-guard-times-*"))
    with monkeypatch.context() as patch:
        patch.setattr(trends, "MAX_BYTES", path.stat().st_size)
        assert trends.trends(tmp_path, plan, normal, record=True)["unavailable"]
        patch.setattr(trends, "MAX_BYTES", 1)
        assert trends.trends(tmp_path, plan, normal, record=False)["unavailable"]
    path.write_text("{}")
    assert trends.trends(tmp_path, plan, normal, record=True)["unavailable"]
    assert path.read_text() == "{}"
    path.unlink()
    path.symlink_to(tmp_path / "untouched")
    assert trends.trends(tmp_path, plan, normal, record=True)["unavailable"]
    assert not path.resolve().exists()
    monkeypatch.setenv("SLOP_GUARD_RUNNER_CLASS", "different")
    assert trends.trends(tmp_path, plan, slow, record=False)["previous_runs"] == 0


def test_report_keeps_test_work_separate_from_wall_time(tmp_path):
    _git(tmp_path, "init")
    _git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    (tmp_path / "verification").mkdir()
    (tmp_path / "verification/guard-tasks.toml").write_text(
        '[python.checks]\na=["same"]\nb=["same"]'
    )
    (tmp_path / "pyproject.toml").touch()
    plan = {
        "engine": "python",
        "areas": {},
        "checks": ["a", "b", "challenge.terminal"],
        "reports": ["checks.xml", "junit.xml"],
        "base_sha": "HEAD",
    }
    checks = (
        '<testsuite><properties><property name="suite" value=".5"/>'
        '<property name="prepare" value=".25"/>'
        '<property name="prepare.check.challenge.terminal" value="1"/>'
        '<property name="prepare.check.challenge.unknown" value="100"/></properties>'
        '<testcase name="challenge.terminal" time="3"/></testsuite>'
    )
    junit = (
        '<testsuite><testcase name="cost" classname="app" time="7"/>'
        '<testcase name="other" time="NaN"/></testsuite>'
    )
    raw = {"checks.xml": checks, "junit.xml": junit}
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps({"plan": plan, "reports": raw, "runner_seconds": 5}))
    item: dict = {
        "ok": True,
        "receipt": str(path),
        "plan": plan,
        "observed": {"junit": {"executed": 2}},
        "report_sha256": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in raw.items()},
    }
    project = inspect_project(tmp_path)
    performance.attach(project, "audit", {"python": item})
    cost = item["performance"]
    assert cost["tests"]["summed_seconds"] == 7
    assert cost["runner_seconds"] == 5
    assert cost["breakdown_seconds"] == {
        "suite": 0.5,
        "verification_overhead": 4.5,
        "preparation": 1.25,
        "challenges": 2,
        "unattributed": 1.25,
    }
    assert cost["repeated_commands"] == [["a", "b"]]
    text = " ".join(performance.summary(cost))
    assert "Total verification  3 lines (+3)" in text
    assert "Growth  verification/guard-tasks.toml (+3)" in text
    assert "verification overhead 4.500s" in text
    assert "app::cost" in text
    assert "{{once}}" in text
    assert "--guard-elapsed-ms" in str(
        performance._advice({"check.challenge.performance": 3}, [], {})
    )
    assert "timeout" in text
    assert "slow success" in text
    assert "identical" in text
    assert not list((tmp_path / ".git").glob("slop-guard-times-*"))
    item["report_sha256"]["junit.xml"] = "changed"
    performance.attach(project, "audit", {"python": item})
    assert item["ok"]
    assert "unavailable" in performance.summary(item["performance"])[0]


def test_area_size_counts_untracked_staged_and_deleted_files(tmp_path):
    _git(tmp_path, "init")
    root = tmp_path / "sub"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    old = root / "tests/old.py"
    old.write_text("pass\n")
    (root / "src/a.py").write_text("a=1\n")
    _git(tmp_path, "add", ".")
    _git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-m",
        "base",
    )
    old.unlink()
    (root / "src/a.py").write_text("a=1\nb=2")
    _git(root, "add", "src")
    (root / "tests/cases.py").write_text("def test_it():\n    assert True\n")
    (root / "src/a.spec.ts").write_text("run()")
    (root / "tests/old.snap").write_text("a snapshot")
    (root / "slop-guard.toml").write_text(
        '[python]\n[[python-verification.areas]]\nid="orders"\npaths=["src","tests"]\n'
        '[[python-verification.areas]]\nid="absent"\npaths=["docs"]\n[ts]'
    )
    project = inspect_project(root)
    result = footprint(project, "python", "HEAD")
    assert (
        result["areas"]["orders"]
        == result["lines"]
        == {
            "source": 2,
            "source_delta": 1,
            "tests": 2,
            "tests_delta": 1,
            "test_statements": 2,
            "snapshots": 1,
            "snapshots_delta": 1,
            "verification_total": 3,
            "verification_total_delta": 2,
        }
    )
    with pytest.raises(GitTrustError):
        footprint(project, "python", "missing-base")
    (root / "tests/cases.py").write_text("broken syntax")
    (root / "tests/binary.snap").write_bytes(b"\0")
    (root / "tests/large.snap").write_bytes(b"x" * 2_000_001)
    partial = footprint(inspect_project(root), "python", "HEAD")["lines"]
    assert partial["unmeasured_files"] == 2
    assert partial["tests"] == 1
    assert set(result["areas"]) == {"orders"}
    assert result["verification_lines_per_source_line"] == 1.5
    (root / "tests/cases.py").unlink()
    (root / "verification").mkdir()
    (root / "verification/run").write_text("one\ntwo\nthree\n")
    (root / "verification/config.toml").write_text("key=true")
    moved = footprint(inspect_project(root), "python", "HEAD")
    assert moved["lines"]["tests_delta"] == -1
    assert moved["lines"]["verification_total_delta"] == 4
    assert moved["largest_growth"][0] == {"path": "verification/run", "delta": 3}
    assert "shrank" in performance._size_advice(moved)[0]
    assert "Partial" in performance._size_advice(moved)[1]
    assert footprint(project, "ts", "HEAD")["lines"]["tests"] == 1


def test_failed_runner_replays_only_its_own_partial_timings(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT", raising=False)
    _git(tmp_path, "init")
    _git(
        tmp_path,
        "-c",
        "user.name=A",
        "-c",
        "user.email=a@example.org",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    (tmp_path / "pyproject.toml").touch()
    project = inspect_project(tmp_path)
    plan = {
        "engine": "python",
        "base_sha": "HEAD",
        "checks": [],
        "areas": {},
        "reports": ["junit.xml"],
    }
    raw = {
        "junit.xml": '<testsuite><testcase name="exit" time="20"><failure/></testcase></testsuite>',
        "failure.json": json.dumps(
            {"phase": "suite", "phase_seconds": {"suite": 21, "future": 8}, "exit_code": 1}
        ),
    }
    digests = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in raw.items()}
    path = tmp_path / "receipt.json"
    path.write_text(
        json.dumps({"plan": plan, "runner_seconds": 22, "reports": raw, "report_sha256": digests})
    )
    item: dict = {"ok": False, "plan": plan, "report_sha256": digests, "receipt": str(path)}
    performance.attach(project, "verify", {"python": item})
    cost = item["performance"]
    assert cost["failure"]["kind"] == "test_failure"
    assert cost["phase_seconds"] == {"suite": 21}
    assert "Failed test  exit  20.000s" in str(performance.summary(cost))
    performance.attach(project, "evidence", {"python": item})
    assert cost == item["performance"]
    assert not list((tmp_path / ".git").glob("slop-guard-times-*"))
    item["report_sha256"] = {}
    performance.attach(project, "audit", {"python": item})
    assert item["performance"]["unavailable"]


def test_failure_kinds_require_the_corresponding_managed_command(tmp_path):
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "verification").mkdir()
    (tmp_path / rules.BRIDGE).write_text(rules.LAUNCH)
    (tmp_path / automation.LOCAL).write_text(automation.template())
    (tmp_path / automation.REGRESSIONS).touch()
    (tmp_path / "uv.lock").touch()
    project = inspect_project(tmp_path)
    plan = {
        "engine": "python",
        "checks": ["challenge.examples", "custom", "local.feedback"],
        "reports": [],
    }
    commands = automation.commands(project, "python")
    commands["challenge.examples"] = rules.command("python", "challenge.examples")
    for name, expected in (
        ("challenge.examples", "stale_probe"),
        ("local.feedback", "stale_probe"),
        ("custom", "check_failed"),
        ("challenge.examples", "probe_error"),
    ):
        phase = "check." + name
        raw = {
            "failure.json": json.dumps(
                {"phase": phase, "phase_seconds": {phase: 1}, "exit_code": 81}
            )
        }
        assert diagnostics.diagnose(project, plan, raw, commands, [])["kind"] == expected
        commands[name] = ["custom"]
    assert diagnostics.failed_cases("") == []
    assert diagnostics.failed_cases("broken") == []
    assert performance._samples("broken", checks=False) == {}


def test_review_preserves_the_original_startup_requirement(tmp_path):
    _git(tmp_path, "init")
    plan = {"engine": "python", "areas": {}, "base_sha": "HEAD"}
    old = budgets.limits({"probe": [{"argv": ["cli", "quote"], "budget_ms": 8000}]})
    new = budgets.limits({"probe": [{"argv": ["cli", "quote"], "budget_ms": 3000}]})
    assert "could not" in budgets.advice(budgets.against_base(tmp_path, plan, new))[0]
    assert not trends.trends(tmp_path, plan, {"runner": 20}, record=True, limits=old)[
        "budget_changes"
    ]
    review = trends.trends(tmp_path, plan, {"runner": 13}, record=True, limits=new)
    assert review["previous_runs"] == 0
    assert "from 8000 to 3000 ms" in budgets.advice(review["budget_changes"])[0]
    assert not trends.trends(tmp_path, plan, {}, record=False, limits=old)["budget_changes"]
    (tmp_path / "verification").mkdir()
    (tmp_path / rules.MANIFEST).write_text('[[python.probe]]\nargv=["cli","quote"]\nbudget_ms=8000')
    _git(tmp_path, "add", ".")
    _git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-m",
        "base",
    )
    assert not budgets.against_base(tmp_path, plan, old)
    assert budgets.against_base(tmp_path, plan, new)[0]["source"] == "git_base"
    assert budgets.against_base(tmp_path, plan, {})[0]["after_ms"] == []
    assert deadlines.probe_advice(
        {"probe": [{"capability": "terminal", "current": "print(result)"}]}
    )
