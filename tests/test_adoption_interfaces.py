"""Installed interfaces, producer isolation and independent completion verdicts."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from adoption_fixtures import justify, update
from adoption_fixtures import project as new_project

from slop_guard.adoption import consumer
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.cli import main
from slop_guard.adoption.cli_coverage import subprocess_coverage
from slop_guard.adoption.engines import Reports
from slop_guard.adoption.interfaces import CONSUMER, distributions, interfaces
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.progress import next_task, progress, summary
from slop_guard.adoption.setup import TASKS, Options, apply, propose

PACKAGE = """[project]
name = "post-tool"
version = "1"
[project.scripts]
parcel = "post.cli:main"
[build-system]
requires = []
[dependency-groups]
dev = ["pytest", "pytest-cov"]
"""
LOCK = """
[[package]]
name = "coverage"
version = "7.14"
[[package]]
name = "pytest-cov"
version = "7.0"
"""


def _package(root):
    (root / "src/post").mkdir(parents=True)
    (root / "src/post/__init__.py").touch()
    (root / "tests").mkdir()
    (root / "tests/test_rates.py").touch()
    (root / "pyproject.toml").write_text(PACKAGE)
    (root / "uv.lock").write_text(LOCK)


def test_names_stay_bound_to_the_adopted_contract(tmp_path, capsys):
    _package(tmp_path)
    before = inspect_project(tmp_path)
    spec = distributions(before)["python"]
    assert spec.imports == ("post",)
    assert "missing required check" in str(summary(progress(before, assess(before, {}), {})))
    changes = propose(before, Options())
    preview = apply(tmp_path, changes, preview=True)
    assert not (tmp_path / CONSUMER).exists()
    apply(tmp_path, changes, preview=False)
    for edit in preview:
        assert (tmp_path / edit["path"]).read_text() == edit["content"]
    project = inspect_project(tmp_path)
    assert not propose(project, Options(tasks=True)).contents
    installed = project.verification["python"].areas[-1]
    assert {"src", "pyproject.toml", "uv.lock", "verification"} <= set(installed.paths)
    assert installed.checks == (spec.check,)
    command = tomllib.loads((tmp_path / TASKS).read_text())["python"]["checks"][spec.check]
    assert json.loads(command[-1]) == ["python", ["post"], ["parcel"]]
    assert main(["status", str(tmp_path)]) == 0
    assert "configured  import post, parcel" in capsys.readouterr().out
    old_policy = (tmp_path / POLICY).read_text()
    (tmp_path / "pyproject.toml").write_text(PACKAGE.replace("parcel =", "renamed ="))
    changed = inspect_project(tmp_path)
    assert not interfaces(changed, {})[0]["required"]
    assert not propose(changed, Options(tasks=True)).contents
    assert (tmp_path / POLICY).read_text() == old_policy


def test_upgrade_untouched_tasks_but_keep_custom_files(tmp_path):
    _package(tmp_path)
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text('[dependency-groups]\ndev = ["pytest", "pytest-cov"]')
    apply(tmp_path, propose(inspect_project(tmp_path), Options(tasks=True)), preview=False)
    original = (tmp_path / TASKS).read_text()
    manifest.write_text(PACKAGE)
    (tmp_path / TASKS).write_text(original + "\ncustom = ['x']\n")
    changes = propose(inspect_project(tmp_path), Options())
    assert not changes.contents
    assert "Preserved custom" in str(changes.warnings)
    (tmp_path / TASKS).write_text(original)
    changes = propose(inspect_project(tmp_path), Options())
    assert {TASKS, CONSUMER, POLICY} <= set(changes.contents)
    apply(tmp_path, changes, preview=False)
    assert interfaces(inspect_project(tmp_path), {})[0]["required"]
    assert not propose(inspect_project(tmp_path), Options()).contents


@pytest.mark.parametrize(
    ("extra", "edit"),
    [
        ("", True),
        ("[tool.coverage.run]\nbranch = true", True),
        ('[tool.coverage.run]\npatch = ["execv"]', False),
        ('[tool.coverage.run]\npatch = ["subprocess"]', False),
        ("[tool]\ncoverage = {}", False),
    ],
)
def test_preserve_coverage_and_existing_cli_tests(tmp_path, extra, edit):
    _package(tmp_path)
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text(PACKAGE + extra)
    (tmp_path / "tests/test_guard_cli.py").write_text("EXISTING = True")
    changes = subprocess_coverage(inspect_project(tmp_path), ("parcel",), [])
    assert ("pyproject.toml" in changes) == edit
    assert "tests/test_guard_cli.py" not in changes
    if edit:
        updated = tomllib.loads(changes["pyproject.toml"])["tool"]["coverage"]["run"]
        assert updated["patch"] == ["subprocess"]
        if extra:
            assert updated["branch"] is True
    (tmp_path / "uv.lock").write_text(LOCK.replace("7.14", "7.9"))
    assert not subprocess_coverage(inspect_project(tmp_path), ("parcel",), [])


def test_completion_requires_full_replay_and_required_interface(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "slop_guard.adoption.assessment.challenged",
        lambda *_: dict.fromkeys(("types", "history", "duplication"), "tested"),
    )
    _package(tmp_path)
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text(
        PACKAGE.replace("[project.scripts]", 'import-names=["post"]\n[project.scripts]')
    )
    apply(tmp_path, propose(inspect_project(tmp_path), Options()), preview=False)
    project = inspect_project(tmp_path)
    checks = ["adoption." + str(row["id"]) for row in assess(project, {}) if row["selected"]]
    shipped = distributions(project)["python"].check
    reports: Reports = {
        "python": {
            "ok": True,
            "plan": {"checks": checks, "tests": []},
            "observed": {"checks": {"cases": [*checks, shipped]}},
        }
    }
    rows = assess(project, reports)
    missing_replay = progress(project, rows, {})
    assert not missing_replay["complete"]
    assert not missing_replay["local_complete"]
    no_plan = progress(project, rows, reports)
    assert not no_plan["complete"]
    assert not no_plan["local_complete"]
    checks.append(shipped)
    no_rationale = progress(project, rows, reports)
    assert set(no_rationale["actionable"]) == {"composition", "custom-rules"}
    assert not no_rationale["local_complete"]
    justify(tmp_path)
    project = inspect_project(tmp_path)
    result = progress(project, rows, reports)
    assert result["complete"]
    assert result["local_complete"]
    assert "complete for selected" in str(summary(result))
    assert next_task(rows, result, None) is None
    reports["python"]["ok"] = False
    failed = progress(project, rows, reports)
    assert not failed["complete"]
    assert not failed["local_complete"]


def test_node_bins_and_exports_are_required(tmp_path):
    package = {
        "name": "@example/parcel",
        "bin": "bin.mjs",
        "exports": {".": "./index.js", "./api": "./api.js"},
    }
    (tmp_path / "package.json").write_text(json.dumps(package))
    project = inspect_project(tmp_path)
    spec = distributions(project)["ts"]
    assert spec.imports == ("@example/parcel", "@example/parcel/api")
    assert spec.commands == ("parcel",)
    assert "--no-project" in spec.task()
    assert {"package.json", "pnpm-lock.yaml", "src"} <= set(
        tomllib.loads(spec.area(["src"]))["ts-verification"]["areas"][0]["paths"]
    )


@pytest.mark.parametrize("engine", ["python", "ts"])
def test_clean_consumer_fails_for_missing_original_command(tmp_path, monkeypatch, engine):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify", json.dumps([engine, ["lib"], ["parcel"]])])
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    ran = []
    binaries = []

    def invoke(command, *, cwd, env, **kwargs):
        assert "PYTHONPATH" not in env
        assert kwargs["check"]
        ran.append(command)
        if command[:2] == ("uv", "build"):
            (cwd / "dist").mkdir()
            (cwd / "dist/parcel.whl").touch()
        elif command[:2] == ("npm", "pack"):
            (Path(command[-1]) / "parcel.tgz").touch()
        elif command[1] in ("install", "pip"):
            folder = cwd / ("consumer/bin" if engine == "python" else "node_modules/.bin")
            folder.mkdir(parents=True)
            (folder / ("renamed" if binaries else "parcel")).touch()
            binaries.append(folder)

    monkeypatch.setattr(subprocess, "run", invoke)
    consumer.check_installed()
    assert ran[-1][-1] == "--help"
    assert ran[-2][-1] == "lib"
    assert not binaries[0].exists()
    with pytest.raises(FileNotFoundError, match="Missing installed command 'parcel'"):
        consumer.check_installed()
    with pytest.raises(ValueError, match="unsupported command"):
        consumer._command(tmp_path, "../outside")
    monkeypatch.setattr(sys, "argv", ["consumer", '["unknown", [], []]'])
    with pytest.raises(ValueError, match="Unknown consumer"):
        consumer.check_installed()


def test_default_python_import_without_command(tmp_path):
    _package(tmp_path)
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text(PACKAGE.replace('parcel = "post.cli:main"', ""))
    assert distributions(inspect_project(tmp_path))["python"].imports == ("post_tool",)


def test_manifest_binding_preserves_custom_installed_command_and_requires_evidence(tmp_path):
    new_project(tmp_path)
    (tmp_path / "pdm.lock").touch()
    (tmp_path / "pyproject.toml").write_text(PACKAGE)
    spec = distributions(inspect_project(tmp_path))["python"]
    policy = tmp_path / POLICY
    policy.write_text(
        policy.read_text() + f'\n[[python-verification.areas]]\nid="wheel"\n'
        f'paths=["src", "tests"]\nchecks=["{spec.check}"]\n'
    )
    tasks = tmp_path / TASKS
    tasks.write_text(tasks.read_text() + f'"{spec.check}"=["pdm","run","wheel-test"]\n')
    pending = interfaces(inspect_project(tmp_path), {})[0]
    assert not pending["required"]
    assert all(k in pending["guidance"] for k in ("wheel", spec.manifest, spec.check))
    current = update(tmp_path)
    areas = current.verification["python"].areas
    assert areas[0].paths == ("src", "tests")
    assert areas[1].paths == (spec.manifest,)
    assert tomllib.loads(tasks.read_text())["python"]["checks"][spec.check] == [
        "pdm",
        "run",
        "wheel-test",
    ]
    assert update(tmp_path).verification["python"].areas == areas
    bound = interfaces(current, {})[0]
    assert bound["required"]
    assert not bound["verified"]
    report: dict[str, object] = {
        "ok": True,
        "plan": {"checks": [spec.check]},
        "observed": {"checks": {"cases": [spec.check]}},
    }
    assert interfaces(current, {"python": report})[0]["verified"]


def _interface_reports(mode: str, checks: list[str], shipped: str) -> Reports:
    additions = {
        "unbound": ([shipped], [shipped]),
        "verified": ([shipped], [shipped]),
        "mixed_one_unverified": ([shipped], [shipped]),
        "observed_only": ([], [shipped]),
        "planned_only": ([shipped], []),
        "wrong_digest": (["installed.python.000000000000"], ["installed.python.000000000000"]),
    }
    plan_extra, case_extra = additions[mode]
    reports: Reports = {
        "python": {
            "ok": True,
            "plan": {"checks": [*checks, *plan_extra], "tests": []},
            "observed": {"checks": {"cases": [*checks, *case_extra]}},
        }
    }
    if mode == "mixed_one_unverified":
        reports["ts"] = {
            "ok": True,
            "plan": {"checks": list(checks), "tests": []},
            "observed": {"checks": {"cases": list(checks)}},
        }
    return reports


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("unbound", False),
        ("observed_only", False),
        ("planned_only", False),
        ("wrong_digest", False),
        ("mixed_one_unverified", False),
        ("verified", True),
    ],
)
def test_local_complete_requires_every_shipped_interface_verified(
    tmp_path, monkeypatch, mode, expected
):
    monkeypatch.setattr(
        "slop_guard.adoption.assessment.challenged",
        lambda *_: dict.fromkeys(("types", "history", "duplication", "ci"), "tested"),
    )
    _package(tmp_path)
    mixed = mode == "mixed_one_unverified"
    if mode != "unbound":
        apply(tmp_path, propose(inspect_project(tmp_path), Options()), preview=False)
    if mixed:
        (tmp_path / "package.json").write_text(
            json.dumps(
                {"name": "@example/parcel", "bin": "bin.mjs", "exports": {".": "./index.js"}}
            )
        )
    justify(tmp_path)
    if mixed:
        manifest = tmp_path / "verification/guard-rules.toml"
        manifest.write_text(
            manifest.read_text()
            + "[ts.rationale]\n"
            + 'composition={source="package.json", evidence="name", '
            + 'reason="Keep TypeScript entry points separated from dev scripts"}\n'
            + 'custom-rules={source="package.json", evidence="bin", '
            + 'reason="Keep the declared CLI bin contract explicit"}\n'
        )
    project = inspect_project(tmp_path)
    checks = ["adoption." + str(row["id"]) for row in assess(project, {}) if row["selected"]]
    reports = _interface_reports(mode, checks, distributions(project)["python"].check)
    state = progress(project, assess(project, reports), reports)
    assert state["replay_passed"] is True
    assert state["actionable"] == []
    assert state["rationale_needed"] == {}
    assert state["local_complete"] is expected
    assert state["complete"] is expected
