"""Runner evidence, bindings and recipes stay honest at their less travelled edges."""

import hashlib
import json
import xml.etree.ElementTree as ET

import pytest
from adoption_fixtures import GOOD, project

from slop_guard.adoption import (
    adapter,
    automation,
    costs,
    diagnostics,
    performance,
    provision,
    rules,
    sequence,
    setup,
    toolchains,
)
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.cli_coverage import subprocess_coverage
from slop_guard.adoption.interfaces import distributions
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.progress import progress
from slop_guard.config import SlopGuardConfig
from slop_guard.junit_gate import parse_junit
from slop_guard.scan import scan_repository
from slop_guard.verification.coverage import check_coverage

FORMAT = ["uv", "run", "--locked", "ruff", "format", "--check", "."]
WORKFLOW = (
    "jobs:\n  test:\n    steps:\n      - run: poetry install --extras postgres\n"
    "      - run: poetry run pytest\n"
)


def _properties(path):
    rows = parse_junit(path.read_text()).findall("properties/property")
    return {row.get("name"): row.get("value") for row in rows}


def _receipt(root, plan, raw, seconds):
    digests = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in raw.items()}
    path = root.parent / (root.name + "-receipt.json")
    path.write_text(json.dumps({"plan": plan, "reports": raw, "runner_seconds": seconds}))
    return {"ok": True, "receipt": str(path), "plan": plan, "report_sha256": digests}


def test_reuse_flags_must_be_booleans():
    for flag in ("reuse_preparation", "reuse_checks"):
        message = rf"Use true or false for \[python\] {flag} in verification/guard-tasks\.toml"
        with pytest.raises(TypeError, match=message):
            adapter.prepare_commands({flag: "yes"}, "python")
    settings = {"reuse_checks": True, "reuse_preparation": False, "prepare": ["uv", "sync"]}
    assert adapter.prepare_commands(settings, "python") == [["uv", "sync"]]


def test_terminal_overhead_is_recorded_only_for_instrumented_checks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    line = "Terminal overhead 37 ms, deadline 500 ms"
    command = [*GOOD[:-1], f"print({line!r})", "verification/check-rules"]
    keys = ["adoption.terminal", "challenge.terminal", "adoption.examples"]
    plan = {"engine": "python", "reports": ["checks.xml"], "checks": keys}
    adapter._run(plan, tmp_path, {"checks": dict.fromkeys(keys, command)}, None)
    assert _properties(tmp_path / "checks.xml") == {
        "adoption.terminal.overhead_ms": "37",
        "challenge.terminal.overhead_ms": "37",
    }
    cases = parse_junit((tmp_path / "checks.xml").read_text()).findall("testcase")
    assert [case.get("name") for case in cases] == keys


def test_a_suite_without_an_output_stream_is_recorded_as_a_failed_phase(tmp_path, monkeypatch):
    class Silent:
        stdout = None
        returncode = 0

        def __init__(self, args, **_options):
            self.args = args

        def __enter__(self):
            return self

        def __exit__(self, *_error):
            return False

    monkeypatch.setattr(adapter.subprocess, "Popen", Silent)
    plan = {"engine": "python", "reports": ["junit.xml"], "checks": []}
    with pytest.raises(OSError, match="No suite output stream"):
        adapter._run(plan, tmp_path, {"suite": GOOD}, None)
    failure = json.loads((tmp_path / "failure.json").read_text())
    assert failure["phase"] == "suite"
    assert failure["exit_code"] is None
    assert list(failure["phase_seconds"]) == ["suite"]
    assert not (tmp_path / "timings.json").exists()


def test_cli_misses_include_poetry_scripts_only_under_a_poetry_lock(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[tool.poetry.scripts]\nship = "parcel.cli:main"\n')
    (tmp_path / "src/parcel").mkdir(parents=True)
    (tmp_path / "src/parcel/cli.py").write_text("def main():\n    return 0\n")
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    report = "SF:src/parcel/cli.py\nDA:1,1\nDA:2,0\nend_of_record\n"
    phases = ET.Element("properties")
    adapter._suite_lines(evidence, phases)
    (evidence / "saved.info").write_text(report)
    (evidence / "coverage.info").symlink_to(evidence / "saved.info")
    adapter._suite_lines(evidence, phases)
    (evidence / "coverage.info").unlink()
    (evidence / "coverage.info").write_text(report)
    adapter._suite_lines(evidence, phases)
    assert len(phases) == 0
    (tmp_path / "poetry.lock").touch()
    adapter._suite_lines(evidence, phases)
    assert [(row.get("name"), row.get("value")) for row in phases] == [
        ("suite.cli", '{"src/parcel/cli.py": [2]}')
    ]
    (tmp_path / "uv.lock").touch()
    ignored = ET.Element("properties")
    adapter._suite_lines(evidence, ignored)
    assert len(ignored) == 0


def test_a_run_without_named_checks_saves_its_phase_timings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plan = {"engine": "python", "reports": [], "checks": []}
    adapter._run(plan, tmp_path, {}, None)
    assert not (tmp_path / "timings.json").exists()
    plan = {"engine": "python", "reports": ["junit.xml", "mutation.txt"], "checks": []}
    settings = {"setup": GOOD, "suite": GOOD, "reports": {"mutation.txt": GOOD}}
    adapter._run(plan, tmp_path, settings, None)
    times = json.loads((tmp_path / "timings.json").read_text())
    assert list(times) == ["setup", "suite", "report.mutation.txt"]
    assert costs.standalone(json.dumps(times), plan) == times
    assert not (tmp_path / "checks.xml").exists()


def test_the_boundary_control_needs_a_lock_and_only_cli_entry_points(tmp_path):
    package = tmp_path / "src/parcel"
    package.mkdir(parents=True)
    for name in ("__init__.py", "cli.py", "rates.py"):
        (package / name).touch()
    (tmp_path / "verification").mkdir()
    (tmp_path / automation.LOCAL).write_text(automation.template())
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text('[project.scripts]\nship = "parcel.cli:main"\n')
    assert automation.boundary_target(inspect_project(tmp_path)) is None
    (tmp_path / "uv.lock").touch()
    assert automation.boundary_target(inspect_project(tmp_path)) == "parcel.cli"
    manifest.write_text('[project.scripts]\nship = "parcel.cli:main"\nadmin = "parcel.admin:run"\n')
    mixed = inspect_project(tmp_path)
    assert automation.boundary_target(mixed) is None
    positive = automation.commands(mixed, "python")["local.boundaries"]
    assert positive[-2:] == ['["python", "boundaries", "parcel.cli"]', "positive"]


def test_subprocess_coverage_stays_manual_without_a_supported_manager(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "parcel"\nversion = "1"\n')
    (tmp_path / "pdm.lock").touch()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_rates.py").write_text("def test_rate():\n    assert True\n")
    warnings: list[str] = []
    changes = subprocess_coverage(inspect_project(tmp_path), ("parcel",), warnings)
    assert list(changes) == ["tests/test_guard_cli.py"]
    assert '@pytest.mark.parametrize("command", ["parcel"])' in changes["tests/test_guard_cli.py"]
    assert warnings == ["Check subprocess coverage manually against the locked toolchain."]


def test_a_failed_prepare_phase_is_diagnosed_as_preparation(tmp_path):
    plan = {"engine": "python", "checks": ["lint"], "reports": ["junit.xml"]}
    info = {"phase": "prepare", "phase_seconds": {"prepare": 2.5, "other": 1}, "exit_code": 1}
    failed = [{"kind": "test_failure", "case": "rates::price"}]
    raw = {"failure.json": json.dumps(info)}
    assert diagnostics.diagnose(inspect_project(tmp_path), plan, raw, {}, failed) == {
        "kind": "preparation_failed",
        "phase": "prepare",
        "seconds": 2.5,
        "exit_code": 1,
        "phase_seconds": {"prepare": 2.5},
    }
    assert "frozen install" in diagnostics.GUIDANCE["preparation_failed"]


def test_standalone_timings_and_reused_checks_reach_the_performance_report(tmp_path):
    candidate = project(tmp_path)
    plan = {
        "engine": "python",
        "areas": {},
        "checks": [],
        "reports": ["junit.xml"],
        "base_sha": "HEAD",
    }
    timings = json.dumps({"setup": 0.5, "suite": 2, "check.other": 9})
    raw = {"junit.xml": "<testsuite/>", "timings.json": timings}
    item = _receipt(tmp_path, plan, raw, 4)
    performance.attach(candidate, "audit", {"python": item})
    cost = item["performance"]
    assert cost["phase_seconds"] == {"suite": 2.0, "setup": 0.5}
    assert cost["breakdown_seconds"] == {
        "setup": 0.5,
        "suite": 2.0,
        "unattributed": 1.5,
        "verification_overhead": 2.0,
    }
    assert cost["reused_checks"] == {}
    assert not any("Reused" in row for row in performance.summary(cost))
    keys = ["adoption.library", "installed.python.one"]
    plan = {**plan, "checks": keys, "reports": ["checks.xml"]}
    checks = (
        '<testsuite><properties><property name="reuse.adoption.library" '
        'value="installed.python.one"/></properties><testcase name="adoption.library" time="0"/>'
        '<testcase name="installed.python.one" time="1.5"/></testsuite>'
    )
    item = _receipt(tmp_path, plan, {"checks.xml": checks, "timings.json": timings}, 4)
    performance.attach(candidate, "audit", {"python": item})
    cost = item["performance"]
    assert cost["phase_seconds"] == {
        "check.installed.python.one": 1.5,
        "check.adoption.library": 0.0,
    }
    assert cost["reused_checks"] == {"adoption.library": "installed.python.one"}
    assert "  Reused positive commands for adoption.library" in performance.summary(cost)


def test_a_custom_runner_keeps_its_bindings_and_gets_the_contract_hint(tmp_path):
    project(tmp_path)
    policy = tmp_path / POLICY
    policy.write_text(policy.read_text().replace(json.dumps(setup.TASK_RUNNER), '["pytest", "-q"]'))
    changes = setup.Changes()
    provision.provision(inspect_project(tmp_path), changes)
    assert changes.contents == {}
    assert changes.warnings == [
        "Use the python runner contract to connect adoption checks manually."
    ]
    assert provision._runner_hint("ts", "node verify.mjs") == (
        "Use the ts runner contract to connect adoption checks manually."
    )
    assert provision._runner_hint("ts", None).startswith("Missing runner disables automatic")


def test_the_manifest_area_is_added_only_for_an_installed_check_bound_elsewhere(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires = []\n\n[project]\nname = "parcel"\nversion = "1.0"\n\n'
        '[project.scripts]\nship = "parcel.cli:main"\n'
    )
    candidate = inspect_project(tmp_path)
    check = distributions(candidate)["python"].check
    existing = {check: ["python", "-I", "verification/check-installed"]}
    area = {"id": "engine", "paths": ["src"], "checks": ["lint.ruff"]}
    section = {"runner": setup.TASK_RUNNER, "areas": [area]}
    assert provision._manifest_area(candidate, "python", section, existing) == ""
    area["checks"] = [check]
    assert provision._manifest_area(candidate, "python", section, {}) == ""
    assert provision._manifest_area(candidate, "python", section, existing) == (
        f'\n[[python-verification.areas]]\nid = "require-{check}"\n'
        f'paths = ["pyproject.toml"]\nchecks = ["{check}"]\n'
    )
    area["paths"] = ["src", "pyproject.toml"]
    assert provision._manifest_area(candidate, "python", section, existing) == ""


def test_recipes_follow_the_bound_format_command_and_the_capability(tmp_path):
    candidate = project(tmp_path)
    unbound = sequence._recipe(candidate, "format")
    assert unbound.startswith(
        'Set "adoption.format" in verification/guard-tasks.toml [python.checks] to read-only '
        "argv. For a custom command add [[python.probe]] in verification/guard-rules.toml"
    )
    tasks = tmp_path / adapter.TASKS
    tasks.write_text(tasks.read_text() + '"adoption.format" = ["make", "format-check"]\n')
    custom = sequence._recipe(candidate, "format")
    assert custom.startswith("For a custom command add [[python.probe]]")
    tasks.write_text(f'[python]\n[python.checks]\n"adoption.format" = {json.dumps(FORMAT)}\n')
    assert sequence._recipe(candidate, "format") == (
        "Keep [python.checks] and resume to bind challenge.format. Keep the scope. "
        "Verify bad spacing fails on a production file. See ADAPTERS.md."
    )
    assert sequence._recipe(candidate, "feedback").startswith(
        "Prefer a named regression in the existing suite and a feedback probe"
    )
    assert "Label synthetic cases" not in sequence._recipe(candidate, "examples")
    assert sequence._recipe(candidate, "supply").startswith(
        "In verification/guard-rules.toml set checks.supply to the frozen lock command."
    )
    (tmp_path / rules.MANIFEST).unlink()
    assert sequence._recipe(inspect_project(tmp_path), "supply") == ""


def test_the_clean_ci_task_binds_one_check_and_no_files(tmp_path):
    candidate = project(tmp_path)
    rows = assess(candidate, {})
    state = progress(candidate, rows, {})
    assert "ci" in state["actionable"]
    state["actionable"] = ["ci"]
    task = sequence._task(candidate, rows, state)
    assert task is not None
    assert task["id"] == "ci"
    assert task["files"] == {}
    assert task["checks"] == ["adoption.ci"]
    assert "add [python.ci] with argv" in str(task["recipe"])


def test_the_typescript_preview_names_the_lock_of_the_selected_manager(tmp_path, monkeypatch):
    content = '[ts]\nsource_roots = ["src"]\nauthoritative_lockfile = "pnpm-lock.yaml"\n'
    calls = []

    def invoke(engine, root, command, *args):
        calls.append((engine, root, command, args))
        return 0, {"actions": [{"content": content}], "warnings": []}

    monkeypatch.setattr(setup, "invoke", invoke)
    (tmp_path / "package.json").write_text('{"name": "parcel"}')
    (tmp_path / "package-lock.json").write_text("{}")
    warnings: list[str] = []
    preview = setup._preview(inspect_project(tmp_path), "ts", "strict", warnings)
    assert preview == content.replace("pnpm-lock.yaml", "package-lock.json")
    assert warnings == ["Review [ts].authoritative_lockfile before using multiple lockfiles."]
    assert calls == [("ts", tmp_path, "init", ("--dry-run", "--profile", "strict"))]
    (tmp_path / "yarn.lock").touch()
    unmanaged = setup._preview(inspect_project(tmp_path), "ts", "strict", [])
    assert unmanaged == '[ts]\nsource_roots = ["src"]\n\n'


def test_a_poetry_extra_used_by_ci_is_flagged_for_review(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "parcel"\nversion = "1"\n\n'
        '[tool.poetry.extras]\npostgres = ["psycopg"]\n'
    )
    (tmp_path / "poetry.lock").touch()
    changes = setup.Changes()
    assert setup._suites(inspect_project(tmp_path), setup.Options(), changes) == {"python": []}
    assert changes.warnings == []
    workflows = tmp_path / ".github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text(WORKFLOW)
    setup._suites(inspect_project(tmp_path), setup.Options(), changes)
    note = "Review the Poetry extra used by CI and probes. "
    assert changes.warnings == [note + "Run poetry install --no-interaction --extras postgres."]


def test_misformat_refuses_a_command_outside_the_formatter_catalogue(tmp_path):
    candidate = project(tmp_path)
    for command in (["pytest", "-q"], ["uv", "run", "--locked", "ruff", "check", "."], []):
        with pytest.raises(ValueError, match="Unsupported format command"):
            toolchains.misformat(candidate, "python", tmp_path, command)
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n"
    assert toolchains.misformat(candidate, "python", tmp_path, FORMAT) == "rates.py"
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n\n_guard_format=  123\n"


def test_a_shim_for_an_unlocked_package_cannot_borrow_another_threshold(tmp_path):
    directory = tmp_path / "src/pkg/_shims"
    directory.mkdir(parents=True)
    doc = '"""SHIM(fake-pkg): upstream stub is missing\nRemove when: real >= 9.0"""\n'
    (directory / "compat.py").write_text(doc)
    (tmp_path / "uv.lock").write_text('[[package]]\nname="real"\nversion="3.0"')
    config = SlopGuardConfig(source_roots=("src",), shim_paths=("src/pkg/_shims",))
    findings = [f for f in scan_repository(tmp_path, config) if f.blocking]
    assert [(f.rule, f.fingerprint) for f in findings] == [("shim-unknown-package", "fake-pkg")]
    assert findings[0].message == "SHIM(fake-pkg) references package not present in the lockfile."
    (directory / "compat.py").write_text(doc.replace("SHIM(fake-pkg)", "SHIM(real)"))
    assert not [f for f in scan_repository(tmp_path, config) if f.blocking]


def test_branch_sampling_skips_sources_without_decision_records(tmp_path):
    (tmp_path / "src").mkdir()
    for name in ("alpha.py", "beta.py"):
        (tmp_path / "src" / name).write_text("LIMIT = 3\nif LIMIT:\n    LIMIT = 4\n")
    report = (
        "SF:src/alpha.py\nDA:1,1\nDA:2,1\nDA:3,1\nend_of_record\n"
        "SF:src/beta.py\nDA:1,1\nDA:2,1\nDA:3,1\nBRDA:2,0,0,1\nBRDA:2,0,1,0\nend_of_record\n"
    )
    sample = {"src/alpha.py", "src/beta.py"}
    issues, summary = check_coverage(tmp_path, report, {}, branches=True, sample=sample)
    assert issues == []
    assert list(summary) == ["src/beta.py"]
    issues, summary = check_coverage(tmp_path, report, {}, branches=False, sample=sample)
    assert issues == []
    assert list(summary) == ["src/alpha.py"]
    lines = report.replace("BRDA:2,0,0,1\nBRDA:2,0,1,0\n", "")
    with pytest.raises(ValueError, match="First-edit coverage needs a positive LCOV counter"):
        check_coverage(tmp_path, lines, {}, branches=True, sample=sample)
