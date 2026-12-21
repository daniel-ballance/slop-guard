"""Python pytest coverage scoping, legacy suite/runner migration, and subprocess regression."""

import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest

from slop_guard.adoption.coverage_migrate import (
    TaskProposal,
    migrate_inline_runner,
    migrate_tasks_toml,
    reconcile_tasks,
)
from slop_guard.adoption.coverage_scope import (
    has_bare_cov,
    normalize_roots,
    python_source_roots,
    scope_pytest_command,
)
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.setup import ADAPTER, TASKS, Options, apply, propose
from slop_guard.verification.coverage import check_coverage

UV_PYPROJECT = """[project]
name = "demo"
version = "0.1.0"
requires-python = ">=3.12"

[dependency-groups]
dev = ["pytest>=8", "pytest-cov>=7", "coverage>=7.10"]
"""

UV_LOCK = """[[package]]
name = "coverage"
version = "7.14"

[[package]]
name = "pytest-cov"
version = "7.0"
"""

LEGACY_UV_SUITE = [
    "uv",
    "run",
    "--locked",
    "pytest",
    "--cov",
    "--cov-report=lcov:{evidence}/coverage.info",
    "--junitxml={evidence}/junit.xml",
]

LEGACY_POETRY_SUITE = [
    "poetry",
    "run",
    "pytest",
    "--cov",
    "--cov-report=lcov:{evidence}/coverage.info",
    "--junitxml={evidence}/junit.xml",
]


def _uv_repo(root: Path, *, manifest: str = UV_PYPROJECT) -> Path:
    (root / "src/demo").mkdir(parents=True)
    (root / "src/demo/__init__.py").write_text("VALUE = 1\n")
    (root / "tests").mkdir()
    (root / "tests/test_demo.py").write_text("def test_ok():\n    assert True\n")
    (root / "pyproject.toml").write_text(manifest)
    (root / "uv.lock").write_text(UV_LOCK)
    return root


def test_normalize_roots_accepts_relative_paths_and_collapses_scripts():
    assert normalize_roots(["src/", "./src", "src\\pkg"]) == ("src", "src/pkg")
    assert normalize_roots(("packages/b/src", "packages/a/src")) == (
        "packages/a/src",
        "packages/b/src",
    )
    assert normalize_roots(["./"]) == (".",)
    assert normalize_roots(["."]) == (".",)
    assert normalize_roots(["main.py"]) == (".",)
    assert normalize_roots(["scripts/cli.py", "src"]) == ("scripts", "src")
    assert normalize_roots(["pkg/types.pyi"]) == ("pkg",)
    assert normalize_roots(["src", "main.py"]) == (".",)
    assert normalize_roots(["  src  "]) == ("src",)


@pytest.mark.parametrize("bad", ["src", None, 123, [123], ["src", None]])
def test_normalize_roots_rejects_invalid_types(bad):
    with pytest.raises(TypeError):
        normalize_roots(bad)


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [""],
        ["   "],
        ["src\0bad"],
        ["src/{evidence}"],
        ["src/}"],
        ["-v"],
        ["--cov=other"],
        ["./-x"],
        ["/abs/src"],
        ["\\abs"],
        ["C:\\src"],
        ["C:src"],
        ["../outside"],
        ["src/../outside"],
    ],
)
def test_normalize_roots_rejects_unsafe_paths(bad):
    with pytest.raises(ValueError, match=r"source root|character|flag|traversal|relative"):
        normalize_roots(bad)


def test_python_source_roots_resolution_order_and_layouts(tmp_path):
    src_repo = _uv_repo(tmp_path / "src_repo")
    project = inspect_project(src_repo)
    assert python_source_roots(project) == ("src",)
    assert python_source_roots(project, explicit=["custom/pkg"]) == ("custom/pkg",)

    (src_repo / POLICY).write_text('[python]\nsource_roots = ["lib", "scripts/tool.py"]\n')
    assert python_source_roots(inspect_project(src_repo)) == ("lib", "scripts")

    embedded = tmp_path / "embedded"
    embedded.mkdir()
    (embedded / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[tool.slop-guard]\nsource_roots = ["app"]\n'
    )
    assert python_source_roots(inspect_project(embedded)) == ("app",)

    flat = tmp_path / "flat"
    (flat / "orders").mkdir(parents=True)
    (flat / "orders/__init__.py").write_text("X = 1\n")
    (flat / "pyproject.toml").write_text(UV_PYPROJECT)
    assert python_source_roots(inspect_project(flat)) == ("orders",)

    (flat / "legacy").mkdir()
    (flat / "legacy/__init__.py").write_text("Y = 2\n")
    (flat / POLICY).write_text('[python]\nexclude_paths = ["legacy"]\n')
    assert python_source_roots(inspect_project(flat)) == ("orders",)

    workspace = tmp_path / "ws"
    (workspace / "packages/a/src/a").mkdir(parents=True)
    (workspace / "packages/a/src/a/__init__.py").write_text("A = 1\n")
    (workspace / "packages/a/pyproject.toml").write_text('[project]\nname = "a"\n')
    (workspace / "packages/b/pkg").mkdir(parents=True)
    (workspace / "packages/b/pkg/__init__.py").write_text("B = 2\n")
    (workspace / "packages/b/pyproject.toml").write_text('[project]\nname = "b"\n')
    (workspace / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[tool.uv.workspace]\nmembers = ["packages/*"]\n'
    )
    assert python_source_roots(inspect_project(workspace)) == ("packages/a/src", "packages/b")

    script_repo = tmp_path / "script_repo"
    script_repo.mkdir()
    (script_repo / "app.py").write_text("def run():\n    return 1\n")
    (script_repo / "conftest.py").write_text("")
    (script_repo / "test_app.py").write_text("")
    (script_repo / "pyproject.toml").write_text(UV_PYPROJECT)
    assert python_source_roots(inspect_project(script_repo)) == (".",)

    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "conftest.py").write_text("")
    (empty / "test_only.py").write_text("")
    (empty / "pyproject.toml").write_text(UV_PYPROJECT)
    assert python_source_roots(inspect_project(empty)) == ("src",)


def test_scope_pytest_command_and_has_bare_cov():
    assert has_bare_cov(LEGACY_UV_SUITE)
    assert has_bare_cov(["pytest", "--cov"])
    assert not has_bare_cov(["pytest", "--cov=src", "--cov-report=term"])
    assert not has_bare_cov(["pytest", "--cov", "src"])
    assert scope_pytest_command(LEGACY_UV_SUITE, ("src",)) == [
        "uv",
        "run",
        "--locked",
        "pytest",
        "--cov=src",
        "--cov-report=lcov:{evidence}/coverage.info",
        "--junitxml={evidence}/junit.xml",
    ]
    assert scope_pytest_command(["pytest", "--cov"], ("packages/a/src", "packages/b/src")) == [
        "pytest",
        "--cov=packages/a/src",
        "--cov=packages/b/src",
    ]
    assert scope_pytest_command(["pytest", "--cov", "src"], ("pkg",)) == ["pytest", "--cov", "src"]


def test_propose_generates_scoped_suites_and_is_idempotent(tmp_path):
    inline_repo = _uv_repo(tmp_path / "inline")
    changes = propose(inspect_project(inline_repo), Options())
    policy = tomllib.loads(changes.contents[POLICY])
    assert "--cov=src" in policy["python-verification"]["runner"]
    assert "--cov" not in policy["python-verification"]["runner"]
    apply(inline_repo, changes, preview=False)
    repeat = propose(inspect_project(inline_repo), Options())
    assert not repeat.contents
    assert not repeat.warnings

    tasks_repo = _uv_repo(tmp_path / "tasks")
    changes = propose(inspect_project(tasks_repo), Options(tasks=True))
    suite = tomllib.loads(changes.contents[TASKS])["python"]["suite"]
    assert "--cov=src" in suite
    assert "--cov" not in suite
    apply(tasks_repo, changes, preview=False)
    repeat = propose(inspect_project(tasks_repo), Options(tasks=True))
    assert not repeat.contents
    assert not repeat.warnings

    poetry_repo = tmp_path / "poetry"
    (poetry_repo / "orders").mkdir(parents=True)
    (poetry_repo / "orders/__init__.py").write_text("PRICE = 5\n")
    (poetry_repo / "poetry.lock").touch()
    (poetry_repo / "pyproject.toml").write_text(
        '[tool.poetry.group.dev.dependencies]\npytest = "*"\npytest-cov = "*"\n'
    )
    poetry_changes = propose(inspect_project(poetry_repo), Options(tasks=True))
    assert tomllib.loads(poetry_changes.contents[TASKS])["python"]["suite"] == [
        "poetry",
        "run",
        "pytest",
        "--cov=orders",
        "--cov-report=lcov:{evidence}/coverage.info",
        "--junitxml={evidence}/junit.xml",
    ]

    script_repo = tmp_path / "script"
    script_repo.mkdir()
    (script_repo / "main.py").write_text("VALUE = 1\n")
    (script_repo / "pyproject.toml").write_text(UV_PYPROJECT)
    (script_repo / "uv.lock").write_text(UV_LOCK)
    script_changes = propose(inspect_project(script_repo), Options(tasks=True))
    assert "--cov=." in tomllib.loads(script_changes.contents[TASKS])["python"]["suite"]
    apply(script_repo, script_changes, preview=False)
    assert not propose(inspect_project(script_repo), Options(tasks=True)).contents


def test_legacy_tasks_migration_preserves_custom_checks_and_warns_on_custom_cov(tmp_path):
    repo = _uv_repo(tmp_path / "legacy_tasks")
    apply(repo, propose(inspect_project(repo), Options(tasks=True)), preview=False)
    legacy_text = (
        "[python]\n"
        "prepare = [\n"
        '  ["uv", "sync", "--locked"],\n'
        "]\n"
        "suite = [\n"
        '  "uv",\n'
        '  "run",\n'
        '  "--locked",\n'
        '  "pytest",\n'
        '  "--cov", # old unscoped flag\n'
        '  "--cov-report=lcov:{evidence}/coverage.info",\n'
        '  "--junitxml={evidence}/junit.xml",\n'
        "]\n\n"
        "[python.checks]\n"
        '"custom.check" = ["uv", "run", "--locked", "ruff", "check", "."]\n\n'
        "[python.reports]\n"
        '"extra.txt" = ["uv", "run", "--locked", "python", "-c", "pass"]\n'
    )
    (repo / TASKS).write_text(legacy_text)

    plain = propose(inspect_project(repo), Options())
    assert set(plain.contents) == {TASKS}
    parsed = tomllib.loads(plain.contents[TASKS])
    assert parsed["python"]["suite"] == scope_pytest_command(LEGACY_UV_SUITE, ("src",))
    assert parsed["python"]["prepare"] == [["uv", "sync", "--locked"]]
    assert parsed["python"]["checks"] == {
        "custom.check": ["uv", "run", "--locked", "ruff", "check", "."]
    }
    assert parsed["python"]["reports"] == {
        "extra.txt": ["uv", "run", "--locked", "python", "-c", "pass"]
    }
    apply(repo, plain, preview=False)
    assert not propose(inspect_project(repo), Options()).contents
    assert not propose(inspect_project(repo), Options(tasks=True)).contents

    untouched_legacy = (
        f"[python]\nsuite = {json.dumps(LEGACY_UV_SUITE)}\n\n[python.checks]\n\n[python.reports]\n"
    )
    (repo / TASKS).write_text(untouched_legacy)
    (repo / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[project.scripts]\ndemo = "demo:main"\n[build-system]\nrequires = []\n'
    )
    upgraded_cli = propose(inspect_project(repo), Options(tasks=True))
    upgraded_tasks = tomllib.loads(upgraded_cli.contents[TASKS])
    assert "--cov=src" in upgraded_tasks["python"]["suite"]
    assert any(k.startswith("installed.python.") for k in upgraded_tasks["python"]["checks"])


def test_custom_and_unrewritable_tasks_warn_on_bare_cov(tmp_path):
    repo = _uv_repo(tmp_path / "custom_tasks")
    apply(repo, propose(inspect_project(repo), Options(tasks=True)), preview=False)
    custom_bare = (
        '[python]\nsuite = ["uv", "run", "--locked", "pytest", "-q", "--cov", '
        '"--cov-report=lcov:{evidence}/coverage.info", "--junitxml={evidence}/junit.xml"]\n\n'
        "[python.checks]\n\n[python.reports]\n"
    )
    (repo / TASKS).write_text(custom_bare)
    custom_changes = propose(inspect_project(repo), Options(tasks=True))
    assert TASKS not in custom_changes.contents
    assert any("bare --cov" in w and "--cov=src" in w for w in custom_changes.warnings)

    pdm_repo = tmp_path / "pdm"
    (pdm_repo / "src/pkg").mkdir(parents=True)
    (pdm_repo / "src/pkg/__init__.py").write_text("X = 1\n")
    (pdm_repo / "pyproject.toml").write_text('[project]\nname = "p"\n')
    (pdm_repo / "pdm.lock").touch()
    (pdm_repo / "verification").mkdir()
    (pdm_repo / ADAPTER).write_text((repo / ADAPTER).read_text())
    pdm_suite = [
        "pdm",
        "run",
        "pytest",
        "--cov",
        "--cov-report=lcov:{evidence}/coverage.info",
        "--junitxml={evidence}/junit.xml",
    ]
    (pdm_repo / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(pdm_suite)}\n\n[python.checks]\n\n[python.reports]\n"
    )
    pdm_changes = propose(inspect_project(pdm_repo), Options(tasks=True))
    assert TASKS not in pdm_changes.contents
    assert any("bare --cov" in w and "--cov=src" in w for w in pdm_changes.warnings)

    project = inspect_project(repo)
    warnings: list[str] = []
    inline_table = f"python = {{ suite = {json.dumps(LEGACY_UV_SUITE)} }}\n"
    assert migrate_tasks_toml(project, inline_table, warnings) == inline_table
    assert any("bare --cov" in w for w in warnings)

    warnings.clear()
    quoted_key = f'[python]\n"suite" = {json.dumps(LEGACY_UV_SUITE)}\n'
    assert migrate_tasks_toml(project, quoted_key, warnings) == quoted_key
    assert any("bare --cov" in w for w in warnings)

    warnings.clear()
    crafted = (
        "[python]\n"
        f"suite = [ # {'#' * 60}\n"
        '  "uv", "run", "--locked", "pytest",\n'
        '  """--\\\n  cov""",\n'
        '  "--cov-report=lcov:{evidence}/coverage.info",\n'
        '  "--junitxml={evidence}/junit.xml",\n'
        "]\n"
    )
    started = time.monotonic()
    assert migrate_tasks_toml(project, crafted, warnings) == crafted
    assert time.monotonic() - started < 1.0
    assert any("bare --cov" in w for w in warnings)

    warnings.clear()
    assert migrate_tasks_toml(project, "[ts]\nsuite = []\n", warnings) == "[ts]\nsuite = []\n"
    assert migrate_tasks_toml(project, "[python]\n[python.checks]\n", warnings) == (
        "[python]\n[python.checks]\n"
    )
    assert warnings == []

    (repo / TASKS).write_text('[python]\nsuite = ["uv", "run", "--locked", "pytest", "--cov"\n')
    malformed = propose(inspect_project(repo), Options())
    assert TASKS not in malformed.contents
    assert any(f"Could not parse {TASKS}; preserving bare --cov." in w for w in malformed.warnings)

    ts_only = tmp_path / "ts_only"
    (ts_only / "src").mkdir(parents=True)
    (ts_only / "src/index.ts").write_text("export const x = 1;\n")
    (ts_only / "package.json").write_text('{"name": "ts-only"}\n')
    ts_project = inspect_project(ts_only)
    ts_tasks = "[ts]\nsuite = []\n\n[ts.checks]\n\n[ts.reports]\n"
    assert reconcile_tasks(ts_project, ts_tasks, TaskProposal(ts_tasks, ts_tasks), []) == (
        True,
        None,
    )


def test_legacy_inline_runner_migration_and_custom_preservation(tmp_path):
    repo = _uv_repo(tmp_path / "inline_legacy")
    legacy_policy = (
        "[python-verification]\n"
        f"runner = {json.dumps(LEGACY_UV_SUITE)}\n"
        "min_tests = 25\n\n"
        '[[python-verification.areas]]\nid = "baseline"\npaths = ["src", "tests"]\n\n'
        '[python]\nsource_roots = ["src"]\n'
    )
    (repo / POLICY).write_text(legacy_policy)
    changes = propose(inspect_project(repo), Options())
    assert set(changes.contents) == {POLICY}
    migrated = tomllib.loads(changes.contents[POLICY])
    assert migrated["python-verification"]["runner"] == scope_pytest_command(
        LEGACY_UV_SUITE, ("src",)
    )
    assert migrated["python-verification"]["min_tests"] == 25
    assert migrated["python-verification"]["areas"] == [
        {"id": "baseline", "paths": ["src", "tests"]}
    ]
    apply(repo, changes, preview=False)
    repeat = propose(inspect_project(repo), Options())
    assert not repeat.contents
    assert not repeat.warnings

    nested_policy = (
        '[python]\nsource_roots = ["src"]\n\n'
        "[python.verification]\n"
        f"runner = {json.dumps(LEGACY_UV_SUITE)}\n"
    )
    (repo / POLICY).write_text(nested_policy)
    nested = propose(inspect_project(repo), Options())
    assert POLICY not in nested.contents
    assert any("bare --cov" in w and "--cov=src" in w for w in nested.warnings)

    custom_inline = (
        "[python-verification]\n"
        'runner = ["uv", "run", "--locked", "pytest", "-q", "--cov", '
        '"--cov-report=lcov:{evidence}/coverage.info", "--junitxml={evidence}/junit.xml"]\n\n'
        '[python]\nsource_roots = ["src"]\n'
    )
    (repo / POLICY).write_text(custom_inline)
    custom = propose(inspect_project(repo), Options())
    assert POLICY not in custom.contents
    assert any("bare --cov" in w and "--cov=src" in w for w in custom.warnings)

    embedded = tmp_path / "embedded_legacy"
    (embedded / "src/app").mkdir(parents=True)
    (embedded / "src/app/__init__.py").write_text("X = 1\n")
    (embedded / "pyproject.toml").write_text(
        UV_PYPROJECT
        + '\n[tool.slop-guard]\nsource_roots = ["src"]\n'
        + f"[tool.slop-guard-verification]\nrunner = {json.dumps(LEGACY_POETRY_SUITE)}\n"
    )
    embedded_changes = propose(inspect_project(embedded), Options())
    assert POLICY not in embedded_changes.contents
    assert any(
        "[tool.slop-guard-verification] runner in pyproject.toml" in w and "--cov=src" in w
        for w in embedded_changes.warnings
    )

    ts_only = tmp_path / "ts_inline"
    (ts_only / "src").mkdir(parents=True)
    (ts_only / "src/index.ts").write_text("export const x = 1;\n")
    (ts_only / "package.json").write_text('{"name": "ts-only"}\n')
    warnings: list[str] = []
    assert migrate_inline_runner(inspect_project(ts_only), "", warnings) == ""
    assert warnings == []


def test_end_to_end_subprocess_coverage_regression(tmp_path):
    root = tmp_path / "repo"
    (root / "src/pkg").mkdir(parents=True)
    (root / "src/pkg/__init__.py").write_text(
        'def cli_entry() -> str:\n    message = "ready"\n    return message\n'
    )
    (root / "tests").mkdir()
    (root / "tests/test_subprocesses.py").write_text(
        "import os\n"
        "import subprocess\n"
        "import sys\n\n\n"
        "def test_temp_script_subprocess(tmp_path):\n"
        '    script = tmp_path / "pool_cleanup.py"\n'
        '    script.write_text("value = 2 + 2\\nassert value == 4\\n")\n'
        "    subprocess.run([sys.executable, str(script)], check=True)\n\n\n"
        "def test_cli_subprocess():\n"
        '    env = {**os.environ, "PYTHONPATH": "src"}\n'
        "    result = subprocess.run(\n"
        '        [sys.executable, "-c", "import pkg; print(pkg.cli_entry())"],\n'
        "        env=env,\n"
        "        capture_output=True,\n"
        "        text=True,\n"
        "        check=True,\n"
        "    )\n"
        '    assert result.stdout.strip() == "ready"\n'
    )
    (root / "pyproject.toml").write_text(
        UV_PYPROJECT
        + '\n[tool.pytest.ini_options]\npythonpath = ["src"]\n'
        + '\n[tool.coverage.run]\npatch = ["subprocess"]\n'
    )
    (root / "uv.lock").write_text(UV_LOCK)

    child_env = {
        key: value for key, value in os.environ.items() if not key.startswith(("COV_", "COVERAGE_"))
    }
    bare_report = root / "bare.info"
    bare_run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--cov",
            f"--cov-report=lcov:{bare_report}",
        ],
        cwd=root,
        env=child_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert bare_run.returncode == 0
    bare_lcov = bare_report.read_text(encoding="utf-8")
    assert "pool_cleanup.py" in bare_lcov
    with pytest.raises(ValueError, match="not in the subpath"):
        check_coverage(root, bare_lcov, {"src/pkg/__init__.py": [[1, 3]]}, branches=False)

    proposed = propose(inspect_project(root), Options(tasks=True))
    generated_suite = tomllib.loads(proposed.contents[TASKS])["python"]["suite"]
    pytest_args = generated_suite[generated_suite.index("pytest") + 1 :]
    assert "--cov=src" in pytest_args
    assert "--cov" not in pytest_args
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    resolved_args = [arg.replace("{evidence}", str(evidence)) for arg in pytest_args]
    scoped_run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *resolved_args],
        cwd=root,
        env=child_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert scoped_run.returncode == 0
    scoped_lcov = (evidence / "coverage.info").read_text(encoding="utf-8")
    sf_lines = [line for line in scoped_lcov.splitlines() if line.startswith("SF:")]
    assert sf_lines == ["SF:src/pkg/__init__.py"]
    errors, summary = check_coverage(
        root, scoped_lcov, {"src/pkg/__init__.py": [[1, 3]]}, branches=False
    )
    assert errors == []
    details = summary["src/pkg/__init__.py"]
    assert isinstance(details, dict)
    assert details["measured"] == [1, 2, 3]
    assert details["missed"] == []


def test_python_source_roots_exclude_paths_replace_defaults_and_normalize(tmp_path):
    empty_excl = tmp_path / "empty_excl"
    (empty_excl / "migrations").mkdir(parents=True)
    (empty_excl / "migrations/__init__.py").write_text("REV = 1\n")
    (empty_excl / "pyproject.toml").write_text(UV_PYPROJECT)
    (empty_excl / POLICY).write_text("[python]\nexclude_paths = []\n")
    assert python_source_roots(inspect_project(empty_excl)) == ("migrations",)

    norm_excl = tmp_path / "norm_excl"
    (norm_excl / "orders").mkdir(parents=True)
    (norm_excl / "orders/__init__.py").write_text("X = 1\n")
    (norm_excl / "legacy").mkdir()
    (norm_excl / "legacy/__init__.py").write_text("Y = 2\n")
    (norm_excl / "pyproject.toml").write_text(UV_PYPROJECT)
    (norm_excl / POLICY).write_text('[python]\nexclude_paths = ["./legacy/"]\n')
    assert python_source_roots(inspect_project(norm_excl)) == ("orders",)
