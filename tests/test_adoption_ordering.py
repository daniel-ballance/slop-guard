"""Fast-first adapter ordering preserves evidence dependencies and replay contracts."""

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from adoption_fixtures import project

from slop_guard.adoption import adapter, diagnostics
from slop_guard.junit_gate import parse_junit
from slop_guard.verification import verdict
from slop_guard.verification.plan import Plan


def _log_cmd(log: Path, label: str, extra: str = "") -> list[str]:
    script = (
        f"from pathlib import Path; Path({str(log)!r}).open('a').write({label + '\n'!r}); {extra}"
    )
    return [sys.executable, "-I", "-c", script]


def test_full_plan_orders_fast_checks_before_suite_and_ci_last(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "order.log"
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    fast = [
        "adoption.format",
        "adoption.types",
        "adoption.history",
        "adoption.duplication",
        "adoption.boundaries",
        "adoption.live",
        "boundaries.tach",
        "local.feedback",
        "lock.uv",
        "lint.ruff",
        "challenge.boundaries",
        "challenge.properties",
        "challenge.terminal",
        "contract.live",
    ]
    checks = [
        *fast,
        "adoption.ci",
        "adoption.evidence",
        "custom.evidence",
        "challenge.scripts",
    ]
    plan = {
        "engine": "python",
        "reports": ["junit.xml", "coverage.info", "checks.xml", "mutation.txt"],
        "checks": list(checks),
    }
    check_cmds = {name: _log_cmd(log, f"check.{name}") for name in fast}
    check_cmds["adoption.ci"] = _log_cmd(log, "check.adoption.ci")
    check_cmds["adoption.evidence"] = [
        *_log_cmd(log, "check.adoption.evidence"),
        "{evidence}/coverage.info",
    ]
    check_cmds["challenge.scripts"] = _log_cmd(log, "check.challenge.scripts")
    check_cmds["custom.evidence"] = [
        *_log_cmd(log, "check.custom.evidence"),
        "{evidence}/coverage.info",
    ]
    settings = {
        "prepare": _log_cmd(log, "prepare"),
        "setup": _log_cmd(log, "setup"),
        "suite": _log_cmd(log, "suite"),
        "checks": check_cmds,
        "reports": {
            "coverage.info": _log_cmd(log, "report.coverage.info"),
            "mutation.txt": _log_cmd(log, "report.mutation.txt"),
        },
    }
    original_checks = list(plan["checks"])
    adapter._run(plan, evidence, settings, None)
    assert plan["checks"] == original_checks
    expected = [
        "prepare",
        "setup",
        *[f"check.{name}" for name in fast],
        "suite",
        "report.coverage.info",
        "check.adoption.evidence",
        "check.custom.evidence",
        "check.challenge.scripts",
        "check.adoption.ci",
        "report.mutation.txt",
    ]
    assert log.read_text().splitlines() == expected


def test_early_check_failure_skips_suite_ci_and_reports(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    candidate = project(tmp_path)
    log = tmp_path / "order.log"
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    plan = {
        "engine": "python",
        "reports": ["junit.xml", "coverage.info", "checks.xml", "mutation.txt"],
        "checks": ["lint.ruff", "challenge.boundaries", "adoption.ci"],
    }
    settings = {
        "suite": _log_cmd(log, "suite"),
        "checks": {
            "lint.ruff": _log_cmd(log, "check.lint.ruff"),
            "challenge.boundaries": [sys.executable, "-I", "-c", "raise SystemExit(81)"],
            "adoption.ci": _log_cmd(log, "check.adoption.ci"),
        },
        "reports": {"mutation.txt": _log_cmd(log, "report.mutation.txt")},
    }
    with pytest.raises(subprocess.CalledProcessError):
        adapter._run(plan, evidence, settings, None)
    assert log.read_text().splitlines() == ["check.lint.ruff"]
    raw = {"failure.json": (evidence / "failure.json").read_text()}
    detail = diagnostics.diagnose(candidate, plan, raw, settings["checks"], [])
    assert detail["phase"] == "check.challenge.boundaries"
    assert set(detail["phase_seconds"]) == {"check.lint.ruff", "check.challenge.boundaries"}
    assert detail["exit_code"] == 81


def test_suite_failure_blocks_post_suite_and_ci_checks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "order.log"
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    plan = {
        "engine": "python",
        "reports": ["junit.xml", "checks.xml"],
        "checks": ["lint.ruff", "custom.ev", "challenge.scripts", "adoption.ci"],
    }
    settings = {
        "suite": [sys.executable, "-I", "-c", "raise SystemExit(1)"],
        "checks": {
            "lint.ruff": _log_cmd(log, "check.lint.ruff"),
            "custom.ev": [*_log_cmd(log, "check.custom.ev"), "{evidence}/junit.xml"],
            "challenge.scripts": _log_cmd(log, "check.challenge.scripts"),
            "adoption.ci": _log_cmd(log, "check.adoption.ci"),
        },
    }
    with pytest.raises(subprocess.CalledProcessError):
        adapter._run(plan, evidence, settings, None)
    assert log.read_text().splitlines() == ["check.lint.ruff"]
    failure = json.loads((evidence / "failure.json").read_text())
    assert failure["phase"] == "suite"
    assert set(failure["phase_seconds"]) == {"check.lint.ruff", "suite"}


def test_evidence_using_check_reads_suite_and_coverage_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    plan = {
        "engine": "python",
        "reports": ["junit.xml", "coverage.info", "checks.xml"],
        "checks": ["custom.audit"],
    }
    reader = (
        "from pathlib import Path; import sys; assert Path(sys.argv[1]).read_text() == 'lcov-ready'"
    )
    settings = {
        "suite": [
            sys.executable,
            "-I",
            "-c",
            "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('xml-ready')",
            "{evidence}/junit.xml",
        ],
        "reports": {
            "coverage.info": [
                sys.executable,
                "-I",
                "-c",
                "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('lcov-ready')",
                "{evidence}/coverage.info",
            ]
        },
        "checks": {
            "custom.audit": [sys.executable, "-I", "-c", reader, "{evidence}/coverage.info"]
        },
    }
    adapter._run(plan, evidence, settings, None)
    cases = parse_junit((evidence / "checks.xml").read_text()).findall("testcase")
    assert [case.get("name") for case in cases] == ["custom.audit"]


def test_reuse_checks_runs_adoption_ci_before_alias_with_ci_instrumentation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "ci.log"
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    shared_script = (
        "import os; from pathlib import Path; "
        f"Path({str(log)!r}).open('a').write("
        "os.getenv('SLOP_GUARD_PREPARED', 'MISSING') + chr(10)); "
        "print('Guard preparation 0.125000s')"
    )
    shared_cmd = [sys.executable, "-I", "-c", shared_script, "verification/check-rules"]
    plan = {
        "engine": "python",
        "reports": ["checks.xml"],
        "checks": ["adoption.alias", "adoption.ci"],
    }
    settings = {
        "reuse_checks": True,
        "checks": {"adoption.alias": shared_cmd, "adoption.ci": shared_cmd},
    }
    cache = str(tmp_path / "prep-cache")
    adapter._run(plan, evidence, settings, cache)
    assert log.read_text().splitlines() == [cache]
    tree = parse_junit((evidence / "checks.xml").read_text())
    assert [case.get("name") for case in tree.findall("testcase")] == [
        "adoption.ci",
        "adoption.alias",
    ]
    props = {row.get("name"): row.get("value") for row in tree.findall("properties/property")}
    assert props["reuse.adoption.alias"] == "adoption.ci"
    assert props["prepare.check.adoption.ci"] == "0.125"


def test_profile_only_plan_and_malformed_command(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "profile.log"
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    plan = {"engine": "python", "reports": ["checks.xml"], "checks": ["nightly.smoke"]}
    settings = {
        "suite": _log_cmd(log, "suite"),
        "checks": {"nightly.smoke": _log_cmd(log, "check.nightly.smoke")},
    }
    adapter._run(plan, evidence, settings, None)
    assert log.read_text().splitlines() == ["check.nightly.smoke"]

    bad_evidence = tmp_path / "bad"
    bad_evidence.mkdir()
    bad_plan = {"engine": "python", "reports": ["junit.xml", "checks.xml"], "checks": ["lint.bad"]}
    with pytest.raises(ValueError, match=r"python\.check\.lint\.bad"):
        adapter._run(
            bad_plan,
            bad_evidence,
            {"suite": _log_cmd(log, "suite"), "checks": {"lint.bad": "not-a-list"}},
            None,
        )
    assert log.read_text().splitlines() == ["check.nightly.smoke"]


def test_custom_check_reading_env_evidence_runs_after_suite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    monkeypatch.setenv("SLOP_GUARD_EVIDENCE", str(evidence))
    log = tmp_path / "env.log"
    plan = {
        "engine": "python",
        "reports": ["junit.xml", "checks.xml"],
        "checks": ["custom.env_reader"],
    }
    reader = (
        "import os; from pathlib import Path; "
        f"Path({str(log)!r}).open('a').write('check.custom.env_reader\\n'); "
        "assert (Path(os.environ['SLOP_GUARD_EVIDENCE']) / 'suite-artifact.txt').read_text() "
        "== 'suite-ready'"
    )
    suite_cmd = (
        "from pathlib import Path; import sys; "
        f"Path({str(log)!r}).open('a').write('suite\\n'); "
        "Path(sys.argv[1]).write_text('suite-ready')"
    )
    settings = {
        "suite": [sys.executable, "-I", "-c", suite_cmd, "{evidence}/suite-artifact.txt"],
        "checks": {"custom.env_reader": [sys.executable, "-I", "-c", reader]},
    }
    adapter._run(plan, evidence, settings, None)
    assert log.read_text().splitlines() == ["suite", "check.custom.env_reader"]
    cases = parse_junit((evidence / "checks.xml").read_text()).findall("testcase")
    assert [case.get("name") for case in cases] == ["custom.env_reader"]


def test_installed_checks_run_after_suite_and_coverage_before_ci(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "installed.log"
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    plan = {
        "engine": "python",
        "reports": ["junit.xml", "coverage.info", "checks.xml"],
        "checks": [
            "lint.ruff",
            "installed.ts.abc123def456",
            "installed.python.abc123def456",
            "adoption.live",
            "adoption.ci",
        ],
    }
    settings = {
        "suite": _log_cmd(log, "suite"),
        "reports": {"coverage.info": _log_cmd(log, "report.coverage.info")},
        "checks": {name: _log_cmd(log, f"check.{name}") for name in plan["checks"]},
    }
    adapter._run(plan, evidence, settings, None)
    assert log.read_text().splitlines() == [
        "check.lint.ruff",
        "check.adoption.live",
        "suite",
        "report.coverage.info",
        "check.installed.ts.abc123def456",
        "check.installed.python.abc123def456",
        "check.adoption.ci",
    ]


def test_verdict_accepts_reordered_checks_and_rejects_missing_or_duplicate(tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    suite = ET.Element("testsuite", name="python", tests="3")
    for name in ("lint.ruff", "challenge.scripts", "adoption.ci"):
        ET.SubElement(suite, "testcase", name=name, time="0.1")
    ET.ElementTree(suite).write(evidence / "checks.xml", encoding="utf-8")
    plan: Plan = {
        "schema_version": 1,
        "engine": "python",
        "full": True,
        "inactive_areas": [],
        "base_sha": "a" * 40,
        "policy_sha": "b" * 40,
        "head_sha": "c" * 40,
        "project": "demo",
        "diff_sha256": "d" * 64,
        "changed": [],
        "areas": {},
        "lines": {},
        "unmapped": [],
        "runner": [],
        "tests": [],
        "min_tests": 0,
        "checks": ["adoption.ci", "lint.ruff", "challenge.scripts"],
        "gates": [],
        "regressions": [],
        "reports": ["checks.xml"],
        "mutation_score": 0.0,
    }
    errors, observed = verdict._evaluate(tmp_path, evidence, plan, set())
    assert errors == []
    checks_obs = observed["checks"]
    assert isinstance(checks_obs, dict)
    assert checks_obs["cases"] == ["adoption.ci", "challenge.scripts", "lint.ruff"]

    ET.SubElement(suite, "testcase", name="lint.ruff", time="0.1")
    ET.ElementTree(suite).write(evidence / "checks.xml", encoding="utf-8")
    dup_errors, _ = verdict._evaluate(tmp_path, evidence, plan, set())
    assert any("lint.ruff" in item for item in dup_errors)

    missing_suite = ET.Element("testsuite", name="python", tests="2")
    for name in ("lint.ruff", "challenge.scripts"):
        ET.SubElement(missing_suite, "testcase", name=name, time="0.1")
    ET.ElementTree(missing_suite).write(evidence / "checks.xml", encoding="utf-8")
    miss_errors, _ = verdict._evaluate(tmp_path, evidence, plan, set())
    assert any("adoption.ci" in item for item in miss_errors)
