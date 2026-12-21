"""Regression tests for exclude_paths in adoption inventory, sources, scripts, and provision."""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest

from slop_guard.adoption import provision, scripts
from slop_guard.adoption.challenges import Trial
from slop_guard.adoption.inventory import (
    POLICY,
    exclude_paths,
    excluded_engine_notes,
    inspect_project,
    sources,
)
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Changes, Options, propose
from slop_guard.discovery import norm_rel


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("suffix", [".ts", ".tsx", ".mts", ".cts", ".svelte"])
def test_python_repo_skips_excluded_ts_fixture_extensions(tmp_path: Path, suffix: str):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "src/app.py", "VALUE = 1\n")
    _write(tmp_path, f"tests/validate-fixtures/sample{suffix}", "export const x = 1;\n")
    _write(
        tmp_path,
        POLICY,
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/validate-fixtures"]\n',
    )

    project = inspect_project(tmp_path)
    assert project.engines == ("python",)
    notes = excluded_engine_notes(project)
    assert any("ts" in note and "exclude_paths" in note for note in notes)


def test_legacy_embedded_tool_slop_guard_exclude_paths_skips_ts_fixtures(tmp_path: Path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "demo"\nversion = "1.0"\n\n'
        '[tool.slop-guard]\nsource_roots = ["src"]\n'
        'exclude_paths = ["tests/validate-fixtures"]\n',
    )
    _write(tmp_path, "src/app.py", "VALUE = 1\n")
    _write(tmp_path, "tests/validate-fixtures/view.tsx", "export const v = 1;\n")

    project = inspect_project(tmp_path)
    assert project.engines == ("python",)


def test_ts_repo_skips_excluded_python_fixtures(tmp_path: Path):
    _write(tmp_path, "package.json", json.dumps({"name": "web", "version": "1.0.0"}))
    _write(tmp_path, "src/index.ts", "export const x = 1;\n")
    _write(tmp_path, "tests/fixtures/helper.py", "X = 1\n")
    _write(
        tmp_path,
        POLICY,
        '[ts]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/fixtures"]\n',
    )

    project = inspect_project(tmp_path)
    assert project.engines == ("ts",)
    notes = excluded_engine_notes(project)
    assert any("python" in note and "exclude_paths" in note for note in notes)


@pytest.mark.parametrize(
    ("extra_file", "policy_extra"),
    [
        (None, '\n[ts]\nsource_roots = ["web"]\n'),
        ("package.json", ""),
        ("tsconfig.json", ""),
    ],
)
def test_mixed_repo_retains_ts_with_explicit_policy_or_root_manifest(
    tmp_path: Path, extra_file: str | None, policy_extra: str
):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "src/app.py", "X = 1\n")
    _write(tmp_path, "web/app.ts", "export const x = 1;\n")
    if extra_file is not None:
        _write(tmp_path, extra_file, "{}")
    _write(
        tmp_path,
        POLICY,
        '[python]\nsource_roots = ["src"]\nexclude_paths = ["web"]\n' + policy_extra,
    )

    assert inspect_project(tmp_path).engines == ("python", "ts")


def test_slop_guard_own_repo_detects_python_only():
    repo_root = Path(__file__).resolve().parents[1]
    assert inspect_project(repo_root).engines == ("python",)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("tests/fixtures", "tests/fixtures"),
        ("tests/fixtures/", "tests/fixtures"),
        ("./tests/fixtures", "tests/fixtures"),
    ],
)
def test_norm_rel_valid_parity_with_ts_policy_path(raw: str, expected: str):
    assert norm_rel(raw) == expected
    assert exclude_paths({"exclude_paths": [raw]}) == (expected,)


@pytest.mark.parametrize("bad", ["", ".", "/abs", "../x", "C:\\abs", "\x00"])
def test_norm_rel_rejected_parity_with_ts_policy_path(bad: str):
    with pytest.raises(ValueError, match="path"):
        norm_rel(bad)
    with pytest.raises(ValueError, match="path"):
        exclude_paths({"exclude_paths": [bad]})


@pytest.mark.parametrize("bad_value", ["tests/fixtures", [123], {"a": "b"}])
def test_exclude_paths_rejects_invalid_types(bad_value: object):
    with pytest.raises(TypeError, match="exclude_paths"):
        exclude_paths({"exclude_paths": bad_value})


def test_sources_rejects_invalid_roots_types(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "src/app.py", "X = 1\n")
    _write(tmp_path, POLICY, '[python]\nsource_roots = ["src"]\n')
    project = inspect_project(tmp_path)

    project.policy["python"]["source_roots"] = [123]
    with pytest.raises(TypeError, match="source_roots"):
        sources(project, "python")


def test_setup_propose_emits_excluded_engine_note(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "src/app.py", "X = 1\n")
    _write(tmp_path, "tests/validate-fixtures/view.ts", "export const v = 1;\n")
    _write(
        tmp_path,
        POLICY,
        '[python]\nsource_roots = ["src"]\nexclude_paths = ["tests/validate-fixtures"]\n',
    )

    changes = propose(inspect_project(tmp_path), Options())
    assert any("Skipped ts engine detection" in w for w in changes.warnings)


def test_migrations_detects_database_package_but_excluded_from_default_sources(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "migrations/001_init.py", "UP = 1\n")
    _write(tmp_path, "src/app.py", "X = 1\n")
    _write(tmp_path, POLICY, '[python]\nsource_roots = ["."]\n')

    project = inspect_project(tmp_path)
    assert "database" in project.packages
    assert "migrations/001_init.py" in project.files
    found = sources(project, "python")
    assert "src/app.py" in found
    assert "migrations/001_init.py" not in found


def test_sources_engine_scoped_excludes_do_not_bleed_across_engines(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "package.json", json.dumps({"name": "demo", "version": "1.0.0"}))
    _write(tmp_path, "tests/test_app.py", "def test_ok():\n    assert True\n")
    _write(tmp_path, "tests/validate-fixtures/sample/run.py", "X = 1\n")
    _write(tmp_path, "tests/validate-fixtures/sample/spec.ts", "export const s = 1;\n")
    _write(
        tmp_path,
        POLICY,
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/validate-fixtures"]\n\n'
        '[ts]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n',
    )

    project = inspect_project(tmp_path)
    py_tests = sources(project, "python", tests=True)
    ts_tests = sources(project, "ts", tests=True)
    assert py_tests == {"tests/test_app.py": "tests"}
    assert ts_tests == {"tests/validate-fixtures/sample/spec.ts": "tests"}


def test_trial_types_skips_excluded_fixture_and_samples_real_test(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "src/app.py", "def add(x: int) -> int:\n    return x + 1\n")
    _write(tmp_path, "tests/test_app.py", "def test_add() -> None:\n    assert 1 == 1\n")
    _write(
        tmp_path,
        "tests/validate-fixtures/sample/run.py",
        "def broken_fixture():\n    return 1\n",
    )
    _write(
        tmp_path,
        POLICY,
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/validate-fixtures"]\n',
    )
    checker = _write(
        tmp_path,
        "verification/fake_ty.py",
        "from pathlib import Path\n"
        "import sys\n"
        "for rel in ('src/app.py', 'tests/test_app.py'):\n"
        "    text = Path(rel).read_text(encoding='utf-8')\n"
        "    if '_guard_count(\"bad\")' in text:\n"
        "        print(f'error[invalid-argument-type]: {Path(rel).name}')\n"
        "        sys.exit(1)\n",
    )

    project = inspect_project(tmp_path)
    trial = Trial(tmp_path, "python", "types", [sys.executable, "-I", str(checker)])
    trial.types(project)

    assert "_guard_count" not in (tmp_path / "tests/test_app.py").read_text(encoding="utf-8")
    assert "_guard_count" not in (tmp_path / "tests/validate-fixtures/sample/run.py").read_text(
        encoding="utf-8"
    )


def test_scripts_candidates_skips_excluded_test_fixtures_unless_named(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "src/app.py", "X = 1\n")
    _write(tmp_path, "scripts/helper.py", "Y = 1\n")
    _write(tmp_path, "verification/probe.py", "Z = 1\n")
    _write(tmp_path, "tests/test_ok.py", "def test_ok():\n    assert True\n")
    _write(tmp_path, "tests/validate-fixtures/ignored.py", "A = 1\n")
    _write(tmp_path, "tests/validate-fixtures/explicit.py", "B = 1\n")
    _write(
        tmp_path,
        POLICY,
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/validate-fixtures"]\n',
    )

    project = inspect_project(tmp_path)
    found = scripts.candidates(
        project,
        {"custom": ["python", "tests/validate-fixtures/explicit.py"]},
    )
    assert "scripts/helper.py" in found
    assert "verification/probe.py" in found
    assert "tests/test_ok.py" in found
    assert "tests/validate-fixtures/explicit.py" in found
    assert "tests/validate-fixtures/ignored.py" not in found


def test_provision_omits_challenge_static_when_files_exist_only_under_exclude_paths(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "tests/validate-fixtures/only_here.py", "X = 1\n")
    _write(
        tmp_path,
        POLICY,
        f"[python-verification]\nrunner = {json.dumps(TASK_RUNNER)}\n"
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/validate-fixtures"]\nmax_function_loc = 60\n',
    )
    _write(tmp_path, ADAPTER, provision.launcher("runner"))
    _write(tmp_path, TASKS, "[python]\n[python.checks]\n")

    changes = Changes()
    provision.provision(inspect_project(tmp_path), changes)
    tasks_text = changes.contents.get(TASKS, (tmp_path / TASKS).read_text(encoding="utf-8"))
    checks = tomllib.loads(tasks_text)["python"]["checks"]
    assert "challenge.static" not in checks


def test_scripts_candidates_and_findings_respect_mixed_engine_excludes(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "package.json", '{"name": "demo", "version": "1.0.0"}\n')
    _write(
        tmp_path,
        "src/app.py",
        "def compute() -> int:\n    secret_token = 42\n    return secret_token\n",
    )
    _write(
        tmp_path,
        "web/app.ts",
        "export function compute(): number {\n"
        "  const tsSecretToken = 42;\n"
        "  return tsSecretToken;\n"
        "}\n",
    )
    _write(tmp_path, "tests/test_ok.py", "def test_ok() -> None:\n    assert True\n")
    _write(tmp_path, "tests/fixtures/ignore.py", 'RAW = "secret_token = 42"\n')
    _write(tmp_path, "tests/fixtures/keep.ts", "export const ok = true;\n")
    _write(
        tmp_path,
        "tests/ts-fixtures/ignore.ts",
        'export const raw = "secret_token = 42";\nexport const ts = "tsSecretToken = 42";\n',
    )
    _write(tmp_path, "tests/fixtures/helper.sh", "echo ok\n")
    _write(tmp_path, "tests/run.sh", "echo ok\n")
    _write(
        tmp_path,
        POLICY,
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/fixtures"]\n\n'
        '[ts]\nsource_roots = ["web"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/ts-fixtures"]\n',
    )

    project = inspect_project(tmp_path)
    assert project.engines == ("python", "ts")

    all_candidates = scripts.candidates(project, {})
    assert "tests/test_ok.py" in all_candidates
    assert "tests/fixtures/keep.ts" in all_candidates
    assert "tests/run.sh" in all_candidates
    assert "tests/fixtures/ignore.py" not in all_candidates
    assert "tests/ts-fixtures/ignore.ts" not in all_candidates
    assert "tests/fixtures/helper.sh" not in all_candidates

    py_candidates = scripts.candidates(project, {}, engine="python")
    assert "tests/test_ok.py" in py_candidates
    assert "tests/run.sh" in py_candidates
    assert "tests/fixtures/ignore.py" not in py_candidates
    assert "tests/ts-fixtures/ignore.ts" not in py_candidates
    assert "tests/fixtures/helper.sh" not in py_candidates

    assert scripts.findings(project, "python", {}) == []
    assert scripts.findings(project, "ts", {}) == []
    named = scripts.findings(project, "python", {"custom": ["python", "tests/fixtures/ignore.py"]})
    assert [row.script for row in named] == ["tests/fixtures/ignore.py"]


def test_provision_challenge_static_aligns_with_python_sources(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\nversion = "1.0"\n')
    _write(tmp_path, "src/types.pyi", "X: int\n")
    _write(tmp_path, "src/fixtures/data.py", "X = 1\n")
    _write(tmp_path, "tests/test_real.py", "def test_ok() -> None:\n    assert True\n")
    _write(tmp_path, "scripts/helper.py", "Y = 2\n")
    _write(
        tmp_path,
        POLICY,
        f"[python-verification]\nrunner = {json.dumps(TASK_RUNNER)}\n"
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["src/fixtures"]\nmax_function_loc = 60\n',
    )
    _write(tmp_path, ADAPTER, provision.launcher("runner"))
    _write(tmp_path, TASKS, "[python]\n[python.checks]\n")

    changes = Changes()
    provision.provision(inspect_project(tmp_path), changes)
    tasks_text = changes.contents.get(TASKS, (tmp_path / TASKS).read_text(encoding="utf-8"))
    assert "challenge.static" not in tomllib.loads(tasks_text)["python"]["checks"]

    _write(tmp_path, "src/app.py", "def ok() -> int:\n    return 1\n")
    changes_with_src = Changes()
    provision.provision(inspect_project(tmp_path), changes_with_src)
    tasks_with_src = changes_with_src.contents.get(
        TASKS, (tmp_path / TASKS).read_text(encoding="utf-8")
    )
    assert "challenge.static" in tomllib.loads(tasks_with_src)["python"]["checks"]


def test_provision_challenge_static_aligns_with_ts_sources(tmp_path: Path):
    _write(tmp_path, "package.json", '{"name": "demo", "version": "1.0.0"}\n')
    _write(tmp_path, "tsconfig.json", '{"compilerOptions": {"strict": true}}\n')
    _write(tmp_path, "src/types.d.ts", "export type Id = string;\n")
    _write(tmp_path, "src/fixtures/a.ts", "export const a = 1;\n")
    _write(tmp_path, "tests/app.test.ts", "export const ok = true;\n")
    _write(
        tmp_path,
        POLICY,
        f"[ts-verification]\nrunner = {json.dumps(TASK_RUNNER)}\n"
        '[ts]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["src/fixtures"]\nmax_function_loc = 60\n',
    )
    _write(tmp_path, ADAPTER, provision.launcher("runner"))
    _write(tmp_path, TASKS, "[ts]\n[ts.checks]\n")

    changes = Changes()
    provision.provision(inspect_project(tmp_path), changes)
    tasks_text = changes.contents.get(TASKS, (tmp_path / TASKS).read_text(encoding="utf-8"))
    assert "challenge.static" not in tomllib.loads(tasks_text)["ts"]["checks"]

    _write(tmp_path, "src/app.ts", "export const ok = (): number => 1;\n")
    changes_with_src = Changes()
    provision.provision(inspect_project(tmp_path), changes_with_src)
    tasks_with_src = changes_with_src.contents.get(
        TASKS, (tmp_path / TASKS).read_text(encoding="utf-8")
    )
    assert "challenge.static" in tomllib.loads(tasks_with_src)["ts"]["checks"]
