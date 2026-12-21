"""Verify source-edit probe capabilities, exclusions, error guidance, and migration flows."""

import json
import sys
import tomllib
from pathlib import Path

import pytest
from adoption_fixtures import CHECK, GOOD, PROBE, project, update

from slop_guard.adoption import challenges, progress, provision, rule_runner, rules
from slop_guard.adoption.assessment import CATALOG, assess
from slop_guard.adoption.inventory import POLICY, SCOPE, inspect_project
from slop_guard.adoption.sequence import _recipe
from slop_guard.adoption.setup import TASKS, Changes

NEW_CAPABILITIES = (
    ("authorization", "api"),
    ("agents", "agent"),
    ("telemetry", "api"),
    ("browser", "browser"),
    ("react", "react"),
    ("mobile", "mobile"),
)
STANDARD_CAPABILITIES = ("duplication", "history", "types")
SCANNER_OWNED_CAPABILITIES = (
    "ci",
    "conformance",
    "evidence",
    "exceptions",
    "inventory",
    "junit",
    "mutation",
    "ratchet",
    "shape",
)
EXTERNAL_CAPABILITIES = (
    "automation",
    "benchmarks",
    "isolation",
    "metrics",
    "model",
    "ownership",
    "proof",
    "review",
    "rollout",
)
UNSUPPORTED_CAPABILITIES = (
    *STANDARD_CAPABILITIES,
    *SCANNER_OWNED_CAPABILITIES,
    *EXTERNAL_CAPABILITIES,
    "unknown-cap",
    " authorization",
)


def _passing_report(names: list[str]) -> dict[str, object]:
    return {
        "ok": True,
        "plan": {"checks": list(names), "tests": []},
        "observed": {"checks": {"cases": list(names)}},
    }


def _probe_manifest(
    capability: str, *, engine: str = "python", check: list[str] | None = None
) -> str:
    probe = PROBE.replace("[[python.probe]]", f"[[{engine}.probe]]").replace(
        'capability = "examples"', f'capability = "{capability}"'
    )
    if check is None:
        return probe
    return f"{probe}[{engine}.checks]\n{capability} = {json.dumps(check)}\n"


def _add_ts_engine(root: Path, *, react: bool = False) -> None:
    (root / "src/widget.ts").write_text("export const PRICE = 42;\n")
    (root / "package.json").write_text('{"name": "parcel", "private": true}\n')
    policy = root / POLICY
    runner = policy.read_text().split("runner=", 1)[1].split("\n", 1)[0]
    react_line = "react = true\n" if react else ""
    policy.write_text(
        policy.read_text()
        + f"[ts-verification]\nrunner={runner}\n"
        + f'[ts]\nsource_roots=["src"]\nmax_function_loc=60\n{react_line}'
    )
    tasks = root / TASKS
    tasks.write_text(tasks.read_text() + "[ts]\n[ts.checks]\n")


def test_extensions_partition_covers_all_blueprint_capabilities():
    new_names = {cap for cap, _ in NEW_CAPABILITIES}
    assert new_names <= rules.EXTENSIONS
    assert len(rules.EXTENSIONS) == 23
    standard = set(STANDARD_CAPABILITIES)
    scanner_owned = set(SCANNER_OWNED_CAPABILITIES)
    external = set(EXTERNAL_CAPABILITIES)
    assert standard == rules.STANDARD
    assert external == set(progress.EXTERNAL)
    groups = (rules.EXTENSIONS, standard, scanner_owned, external)
    assert sum(len(group) for group in groups) == len(CATALOG)
    assert set().union(*groups) == {item.id for item in CATALOG}


@pytest.mark.parametrize(("capability", "package"), NEW_CAPABILITIES)
def test_new_probe_capabilities_end_to_end(tmp_path, monkeypatch, capability, package):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    (tmp_path / SCOPE).write_text(f'packages = ["{package}"]\n')
    (tmp_path / rules.MANIFEST).write_text(_probe_manifest(capability, check=CHECK))
    candidate = update(tmp_path)
    commands = tomllib.loads((tmp_path / TASKS).read_text())["python"]["checks"]
    assert commands[f"adoption.{capability}"] == rules.command("python", capability)
    assert commands[f"challenge.{capability}"] == rules.command("python", f"challenge.{capability}")
    assert capability in rules.required_challenges(candidate)
    rule_runner.execute(candidate, "python", capability)
    rule_runner.execute(candidate, "python", f"challenge.{capability}")
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n"
    with pytest.raises(ValueError, match="Missing declared"):
        challenges.challenge(candidate, "python", capability, GOOD, {})
    reports = {"python": _passing_report(list(commands))}
    assert rules.challenged(candidate, reports)[capability] == "Specific project defect rejected."
    rows = assess(candidate, reports)
    by_id = {row["id"]: row for row in rows}
    assert by_id[capability]["selected"] is True
    assert by_id[capability]["challenged"] is True
    assert by_id[capability]["state"] == "verified"
    assert by_id[capability]["local_control"] == "Specific project defect rejected."
    state = progress.progress(candidate, rows, reports)
    assert capability in state["challenged"]
    assert capability not in state["unprobed_checks"]
    assert capability not in state["pending"]
    assert capability not in state["actionable"]
    assert f"matching probe for {capability}" in _recipe(candidate, capability)
    for omitted in (f"challenge.{capability}", f"adoption.{capability}"):
        missing_reports = {"python": _passing_report([n for n in commands if n != omitted])}
        assert capability not in rules.challenged(candidate, missing_reports)
        missing_rows = assess(candidate, missing_reports)
        missing_row = next(row for row in missing_rows if row["id"] == capability)
        assert missing_row["challenged"] is False
        assert missing_row["state"] == "configured"
        assert capability in progress.progress(candidate, missing_rows, missing_reports)["pending"]


def test_probe_with_existing_task_binding_and_reconciliation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    (tmp_path / SCOPE).write_text('packages = ["api"]\n')
    (tmp_path / rules.MANIFEST).write_text(_probe_manifest("authorization"))
    with pytest.raises(ValueError, match=r"No adoption\.authorization"):
        rules.bind(inspect_project(tmp_path), "python", {}, {})
    tasks = tmp_path / TASKS
    tasks.write_text(f'[python]\n[python.checks]\n"adoption.authorization" = {json.dumps(CHECK)}\n')
    policy = tmp_path / POLICY
    policy.write_text(
        policy.read_text()
        + '\n[[python-verification.areas]]\nid = "require-adoption.authorization"\n'
        'paths = ["."]\nchecks = ["adoption.authorization"]\n'
    )
    candidate = update(tmp_path)
    commands = tomllib.loads(tasks.read_text())["python"]["checks"]
    assert commands["adoption.authorization"] == CHECK
    assert commands["challenge.authorization"] == rules.command("python", "challenge.authorization")
    rule_runner.execute(candidate, "python", "challenge.authorization")
    reports = {"python": _passing_report(list(commands))}
    assert "authorization" in rules.challenged(candidate, reports)
    (tmp_path / rules.MANIFEST).write_text(_probe_manifest("authorization", check=CHECK))
    with pytest.raises(ValueError, match="Reconcile"):
        provision.provision(inspect_project(tmp_path), Changes())


def test_new_capability_rejects_missing_probe_and_weak_commands(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    candidate = project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    manifest.write_text(f"[python.checks]\nauthorization = {json.dumps(CHECK)}\n")
    with pytest.raises(ValueError, match=r"supported challenge for authorization"):
        rules.settings_for(candidate, "python")
    manifest.write_text(_probe_manifest("authorization", check=GOOD))
    weak = update(tmp_path)
    with pytest.raises(ValueError, match=r"expected a rejection"):
        rule_runner.execute(weak, "python", "challenge.authorization")
    unrelated = [*CHECK[:-1], CHECK[-1].replace("wrong price", "other")]
    manifest.write_text(_probe_manifest("authorization", check=unrelated))
    with pytest.raises(ValueError, match=r"expected a rejection"):
        rule_runner.execute(inspect_project(tmp_path), "python", "challenge.authorization")


def test_script_pair_migration_clears_unprobed_checks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    (tmp_path / "uv.lock").write_text("version = 1\n")
    (tmp_path / SCOPE).write_text('packages = ["browser"]\n')
    pair_dir = tmp_path / "verification/adoption"
    pair_dir.mkdir()
    good = pair_dir / "browser.py"
    bad = pair_dir / "browser.negative.py"
    good.write_text("assert True\n")
    bad.write_text("assert True\n")
    paired = update(tmp_path)
    paired_checks = tomllib.loads((tmp_path / TASKS).read_text())["python"]["checks"]
    assert {"adoption.browser", "adoption.browser.negative"} <= set(paired_checks)
    paired_reports = {"python": _passing_report(list(paired_checks))}
    paired_rows = assess(paired, paired_reports)
    paired_state = progress.progress(paired, paired_rows, paired_reports)
    assert "browser" in paired_state["unprobed_checks"]
    assert "browser" not in paired_state["challenged"]
    (tmp_path / rules.MANIFEST).write_text(_probe_manifest("browser", check=CHECK))
    with pytest.raises(ValueError, match="Reconcile"):
        provision.provision(inspect_project(tmp_path), Changes())
    good.unlink()
    bad.unlink()
    (tmp_path / TASKS).write_text("[python]\n[python.checks]\n")
    (tmp_path / POLICY).write_text(
        (tmp_path / POLICY).read_text().split("\n[[python-verification.areas]]", 1)[0] + "\n"
    )
    migrated = update(tmp_path)
    migrated_checks = tomllib.loads((tmp_path / TASKS).read_text())["python"]["checks"]
    assert "adoption.browser.negative" not in migrated_checks
    assert migrated_checks["adoption.browser"] == rules.command("python", "browser")
    assert migrated_checks["challenge.browser"] == rules.command("python", "challenge.browser")
    rule_runner.execute(migrated, "python", "challenge.browser")
    migrated_reports = {"python": _passing_report(list(migrated_checks))}
    migrated_rows = assess(migrated, migrated_reports)
    migrated_state = progress.progress(migrated, migrated_rows, migrated_reports)
    assert "browser" in migrated_state["challenged"]
    assert "browser" not in migrated_state["unprobed_checks"]


def test_typescript_react_probe_and_mixed_engine_credit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    _add_ts_engine(tmp_path, react=True)
    (tmp_path / SCOPE).write_text('packages = ["react"]\n')
    ts_script = (
        "from pathlib import Path; "
        "assert 'PRICE = 42' in Path('src/widget.ts').read_text(), 'wrong ts price'"
    )
    ts_check = [sys.executable, "-I", "-c", ts_script]
    ts_probe = (
        "[[ts.probe]]\n"
        'capability = "react"\n'
        'source = "src/widget.ts"\n'
        'current = "PRICE = 42"\n'
        'defect = "PRICE = 43"\n'
        'failure = "wrong ts price"\n'
        f"[ts.checks]\nreact = {json.dumps(ts_check)}\n"
    )
    (tmp_path / rules.MANIFEST).write_text(_probe_manifest("react", check=CHECK) + ts_probe)
    candidate = update(tmp_path)
    assert candidate.policy["ts"]["react"] is True
    tasks = tomllib.loads((tmp_path / TASKS).read_text())
    py_checks = tasks["python"]["checks"]
    ts_checks = tasks["ts"]["checks"]
    assert ts_checks["adoption.react"] == rules.command("ts", "react")
    assert ts_checks["challenge.react"] == rules.command("ts", "challenge.react")
    rule_runner.execute(candidate, "ts", "react")
    rule_runner.execute(candidate, "ts", "challenge.react")
    assert (tmp_path / "src/widget.ts").read_text() == "export const PRICE = 42;\n"
    partial_py = [name for name in py_checks if name != "challenge.react"]
    partial_reports = {
        "python": _passing_report(partial_py),
        "ts": _passing_report(list(ts_checks)),
    }
    assert "react" not in rules.challenged(candidate, partial_reports)
    full_reports = {
        "python": _passing_report(list(py_checks)),
        "ts": _passing_report(list(ts_checks)),
    }
    assert rules.challenged(candidate, full_reports)["react"] == "Specific project defect rejected."
    rows = {row["id"]: row for row in assess(candidate, full_reports)}
    assert rows["react"]["challenged"] is True
    assert rows["react"]["state"] == "verified"


@pytest.mark.parametrize(("capability", "_package"), NEW_CAPABILITIES)
def test_typescript_settings_and_bindings_for_all_new_capabilities(tmp_path, capability, _package):
    project(tmp_path)
    _add_ts_engine(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    manifest.write_text(_probe_manifest(capability, engine="ts", check=CHECK))
    candidate = inspect_project(tmp_path)
    settings = rules.settings_for(candidate, "ts")
    assert settings["probe"][0]["capability"] == capability
    assert capability in rules.required_challenges(candidate)
    commands: dict[str, list[str]] = {}
    rules.bind(candidate, "ts", commands, {})
    assert commands[f"adoption.{capability}"] == rules.command("ts", capability)
    assert commands[f"challenge.{capability}"] == rules.command("ts", f"challenge.{capability}")


@pytest.mark.parametrize("capability", ["ownership", "ci", "types", "unknown-cap"])
def test_typescript_rejects_unsupported_probe_capability(tmp_path, capability):
    project(tmp_path)
    _add_ts_engine(tmp_path)
    (tmp_path / rules.MANIFEST).write_text(_probe_manifest(capability, engine="ts"))
    with pytest.raises(ValueError, match=rf"Unsupported probe capability {capability!r}"):
        rules.settings_for(inspect_project(tmp_path), "ts")


def test_new_probe_capability_supports_id_fragment_capture(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    manifest = (
        "[[python.probe]]\n"
        'capability = "telemetry"\n'
        'source = "src/rates.py"\n'
        'current = "{{id}} = 42"\n'
        'defect = "{{id}} = 43"\n'
        'failure = "wrong price"\n'
        f"[python.checks]\ntelemetry = {json.dumps(CHECK)}\n"
    )
    (tmp_path / rules.MANIFEST).write_text(manifest)
    candidate = update(tmp_path)
    rule_runner.execute(candidate, "python", "challenge.telemetry")
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n"


@pytest.mark.parametrize("capability", UNSUPPORTED_CAPABILITIES)
def test_unsupported_probe_capabilities_rejected_with_guidance(tmp_path, capability):
    candidate = project(tmp_path)
    (tmp_path / rules.MANIFEST).write_text(_probe_manifest(capability))
    expected_supported = ", ".join(sorted(rules.EXTENSIONS))
    expected_standard = ", ".join(sorted(rules.STANDARD))
    with pytest.raises(ValueError, match=r"Unsupported probe capability") as exc_info:
        rules.settings_for(candidate, "python")
    message = str(exc_info.value)
    assert f"Unsupported probe capability {capability!r} in {rules.MANIFEST}." in message
    assert f"Supported source-edit capabilities: {expected_supported}." in message
    assert (
        f"Standard capabilities ({expected_standard}) are challenged automatically; "
        "[checks] may override their commands." in message
    )


def test_schema_and_control_errors_take_precedence_over_capability_check(tmp_path):
    candidate = project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    schema_cases = (
        _probe_manifest(""),
        _probe_manifest("   "),
        _probe_manifest("authorization").replace('"authorization"', "123"),
        _probe_manifest("unknown-cap").replace('failure = "wrong price"\n', ""),
        _probe_manifest("unknown-cap").replace("PRICE = 43", "PRICE = 42"),
        *(_probe_manifest(cap) + 'slow = "PRICE = 41"\n' for cap, _ in NEW_CAPABILITIES),
        _probe_manifest("ci") + 'slow = "PRICE = 41"\n',
    )
    for text in schema_cases:
        manifest.write_text(text)
        with pytest.raises(ValueError, match="Expected capability, source, current, defect") as exc:
            rules.settings_for(candidate, "python")
        assert "Unsupported probe capability" not in str(exc.value)
    manifest.write_text(_probe_manifest("agents").replace("PRICE = 43", "PRICE = 43 {{once}}"))
    with pytest.raises(ValueError, match=r"Use \{\{once\}\} at most once"):
        rules.settings_for(candidate, "python")
    manifest.write_text(
        "[[python.probe]]\n"
        'capability = "telemetry"\n'
        "slow_ms = 10\n"
        "defect_ms = 20\n"
        'failure = "too slow"\n'
    )
    with pytest.raises(ValueError, match=r"Declare checks\.performance"):
        rules.settings_for(candidate, "python")
