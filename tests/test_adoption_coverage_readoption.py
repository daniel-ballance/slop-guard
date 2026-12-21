"""Re-adoption drift, unrewritable stale suites, malformed tasks, and UTF-8 rewriting."""

import json
import tomllib
from pathlib import Path

from slop_guard.adoption.coverage_scope import (
    includes_tasks,
    migrate_tasks_toml,
    scope_pytest_command,
)
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.setup import TASKS, Options, apply, propose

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


def _uv_repo(root: Path, *, manifest: str = UV_PYPROJECT) -> Path:
    (root / "src/demo").mkdir(parents=True)
    (root / "src/demo/__init__.py").write_text("VALUE = 1\n")
    (root / "tests").mkdir()
    (root / "tests/test_demo.py").write_text("def test_ok():\n    assert True\n")
    (root / "pyproject.toml").write_text(manifest)
    (root / "uv.lock").write_text(UV_LOCK)
    return root


def test_readoption_updates_generated_suites_on_source_roots_and_coverage_drift(tmp_path):
    cli_manifest = (
        UV_PYPROJECT + '\n[project.scripts]\ndemo = "demo:main"\n[build-system]\nrequires = []\n'
    )
    cli_repo = _uv_repo(tmp_path / "cli_drift", manifest=cli_manifest)
    (cli_repo / "lib/extra").mkdir(parents=True)
    (cli_repo / "lib/extra/__init__.py").write_text("E = 1\n")
    initial = propose(inspect_project(cli_repo), Options(tasks=True))
    apply(cli_repo, initial, preview=False)
    assert "--cov=src" in tomllib.loads((cli_repo / TASKS).read_text())["python"]["suite"]

    policy_text = (cli_repo / POLICY).read_text()
    (cli_repo / POLICY).write_text(
        policy_text.replace('source_roots = ["src"]', 'source_roots = ["src", "lib"]')
    )
    for opt in (Options(tasks=True), Options()):
        updated = propose(inspect_project(cli_repo), opt)
        assert TASKS in updated.contents
        assert not any("Preserved custom" in w for w in updated.warnings)
        tasks_data = tomllib.loads(updated.contents[TASKS])["python"]
        assert tasks_data["suite"] == scope_pytest_command(LEGACY_UV_SUITE, ("lib", "src"))
        assert any(k.startswith("installed.python.") for k in tasks_data["checks"])
    apply(cli_repo, propose(inspect_project(cli_repo), Options(tasks=True)), preview=False)
    assert not propose(inspect_project(cli_repo), Options(tasks=True)).contents
    assert not propose(inspect_project(cli_repo), Options()).contents

    inline_repo = _uv_repo(tmp_path / "inline_drift")
    apply(inline_repo, propose(inspect_project(inline_repo), Options()), preview=False)
    (inline_repo / "lib/extra").mkdir(parents=True)
    (inline_repo / "lib/extra/__init__.py").write_text("E = 1\n")
    (inline_repo / POLICY).write_text(
        (inline_repo / POLICY)
        .read_text()
        .replace('source_roots = ["src"]', 'source_roots = ["src", "lib"]')
    )
    inline_updated = propose(inspect_project(inline_repo), Options())
    assert tomllib.loads(inline_updated.contents[POLICY])["python-verification"][
        "runner"
    ] == scope_pytest_command(LEGACY_UV_SUITE, ("lib", "src"))
    apply(inline_repo, inline_updated, preview=False)
    assert not propose(inspect_project(inline_repo), Options()).contents

    cov_drift = _uv_repo(tmp_path / "cov_drift")
    apply(cov_drift, propose(inspect_project(cov_drift), Options(tasks=True)), preview=False)
    (cov_drift / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[tool.coverage.run]\ninclude = ["src/*"]\n'
    )
    to_bare = propose(inspect_project(cov_drift), Options(tasks=True))
    assert tomllib.loads(to_bare.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    apply(cov_drift, to_bare, preview=False)
    assert not propose(inspect_project(cov_drift), Options(tasks=True)).contents

    (cov_drift / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src/demo"]\n'
    )
    to_omit = propose(inspect_project(cov_drift), Options(tasks=True))
    assert tomllib.loads(to_omit.contents[TASKS])["python"]["suite"] == [
        arg for arg in LEGACY_UV_SUITE if arg != "--cov"
    ]
    apply(cov_drift, to_omit, preview=False)
    assert not propose(inspect_project(cov_drift), Options(tasks=True)).contents


def test_unrewritable_stale_generated_suites_malformed_tasks_and_custom_bare_mode(tmp_path):
    repo = _uv_repo(tmp_path / "stale_unrewritable")
    apply(repo, propose(inspect_project(repo), Options(tasks=True)), preview=False)
    (repo / POLICY).write_text(
        (repo / POLICY)
        .read_text()
        .replace('source_roots = ["src"]', 'source_roots = ["src", "lib"]')
    )
    project = inspect_project(repo)
    stale_suite = scope_pytest_command(LEGACY_UV_SUITE, ("src",))
    inline_table = f"python = {{ suite = {json.dumps(stale_suite)} }}\n"
    warnings: list[str] = []
    assert migrate_tasks_toml(project, inline_table, warnings) == inline_table
    assert any("outdated coverage flags" in w and "--cov=lib --cov=src" in w for w in warnings)

    embedded = tmp_path / "embedded_stale"
    (embedded / "src/app").mkdir(parents=True)
    (embedded / "src/app/__init__.py").write_text("X = 1\n")
    (embedded / "pyproject.toml").write_text(
        UV_PYPROJECT
        + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src/app"]\n'
        + '\n[tool.slop-guard]\nsource_roots = ["src"]\n'
        + f"[tool.slop-guard-verification]\nrunner = {json.dumps(stale_suite)}\n"
    )
    embedded_changes = propose(inspect_project(embedded), Options())
    assert POLICY not in embedded_changes.contents
    assert any(
        "outdated coverage flags" in w and "no --cov flag" in w for w in embedded_changes.warnings
    )

    (repo / TASKS).write_text('[python]\nsuite = ["uv", "run", "--locked", "pytest", "--cov"\n')
    malformed_tasks = propose(inspect_project(repo), Options(tasks=True))
    assert TASKS not in malformed_tasks.contents
    assert any(f"Preserved custom {TASKS}" in w for w in malformed_tasks.warnings)

    assert not includes_tasks(
        '[python]\nsuite = ["pytest"]\n[python.checks]\na = ["x"]\n',
        '[python]\nsuite = ["pytest"]\n[python.checks]\na = ["y"]\n',
    )

    short_bare_repo = _uv_repo(
        tmp_path / "custom_short_bare",
        manifest=UV_PYPROJECT + '\n[tool.coverage.run]\nsource = ["src"]\n',
    )
    (short_bare_repo / POLICY).write_text(
        '[python-verification]\nrunner = ["pytest", "--cov"]\n[python]\nsource_roots = ["src"]\n'
    )
    short_changes = propose(inspect_project(short_bare_repo), Options())
    assert POLICY not in short_changes.contents
    assert not any("bare --cov" in w for w in short_changes.warnings)

    utf8_repo = _uv_repo(tmp_path / "utf8_root")
    apply(utf8_repo, propose(inspect_project(utf8_repo), Options(tasks=True)), preview=False)
    (utf8_repo / POLICY).write_text(
        (utf8_repo / POLICY)
        .read_text()
        .replace('source_roots = ["src"]', 'source_roots = ["café"]')
    )
    utf8_changes = propose(inspect_project(utf8_repo), Options(tasks=True))
    assert '"--cov=café"' in utf8_changes.contents[TASKS]
