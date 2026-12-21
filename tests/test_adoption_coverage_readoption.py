"""Conservative re-adoption drift, custom --cov= preservation, and UTF-8 rewriting."""

import json
import tomllib
from pathlib import Path

from slop_guard.adoption.coverage_migrate import includes_tasks, migrate_tasks_toml
from slop_guard.adoption.coverage_scope import scope_pytest_command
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


def test_readoption_preserves_custom_and_drifted_cov_suites_with_warning(tmp_path):
    cli_manifest = (
        UV_PYPROJECT + '\n[project.scripts]\ndemo = "demo:main"\n[build-system]\nrequires = []\n'
    )
    cli_repo = _uv_repo(tmp_path / "cli_drift", manifest=cli_manifest)
    (cli_repo / "lib/extra").mkdir(parents=True)
    (cli_repo / "lib/extra/__init__.py").write_text("E = 1\n")
    apply(cli_repo, propose(inspect_project(cli_repo), Options(tasks=True)), preview=False)
    original_tasks = (cli_repo / TASKS).read_text()
    assert "--cov=src" in tomllib.loads(original_tasks)["python"]["suite"]

    policy_text = (cli_repo / POLICY).read_text()
    (cli_repo / POLICY).write_text(
        policy_text.replace('source_roots = ["src"]', 'source_roots = ["src", "lib"]')
    )
    for opt in (Options(tasks=True), Options()):
        drifted = propose(inspect_project(cli_repo), opt)
        assert TASKS not in drifted.contents
        assert not any("Preserved custom" in w for w in drifted.warnings)
        assert any(
            "custom or outdated coverage flags" in w and "--cov=lib --cov=src" in w
            for w in drifted.warnings
        )
    assert (cli_repo / TASKS).read_text() == original_tasks

    custom_tasks = original_tasks.replace('"--cov=src"', '"--cov=demo.core"')
    (cli_repo / POLICY).write_text(policy_text)
    (cli_repo / TASKS).write_text(custom_tasks)
    for opt in (Options(tasks=True), Options()):
        preserved = propose(inspect_project(cli_repo), opt)
        assert TASKS not in preserved.contents
        assert not any("Preserved custom" in w for w in preserved.warnings)
        assert any(
            "custom or outdated coverage flags" in w and "--cov=src" in w
            for w in preserved.warnings
        )

    multi_custom = original_tasks.replace('"--cov=src"', '"--cov=src", "--cov=scripts"')
    (cli_repo / TASKS).write_text(multi_custom)
    preserved_multi = propose(inspect_project(cli_repo), Options(tasks=True))
    assert TASKS not in preserved_multi.contents
    assert not any("Preserved custom" in w for w in preserved_multi.warnings)
    assert any(
        "custom or outdated coverage flags" in w and "--cov=src" in w
        for w in preserved_multi.warnings
    )

    omitted_custom = original_tasks.replace('"--cov=src", ', "")
    (cli_repo / TASKS).write_text(omitted_custom)
    preserved_omit = propose(inspect_project(cli_repo), Options(tasks=True))
    assert TASKS not in preserved_omit.contents
    assert not any("Preserved custom" in w for w in preserved_omit.warnings)
    assert any(
        "custom or outdated coverage flags" in w and "--cov=src" in w
        for w in preserved_omit.warnings
    )


def test_readoption_preserves_custom_inline_runner_and_upgrades_on_coverage_config(tmp_path):
    inline_repo = _uv_repo(tmp_path / "inline_custom")
    apply(inline_repo, propose(inspect_project(inline_repo), Options()), preview=False)
    policy_before = (inline_repo / POLICY).read_text()
    (inline_repo / POLICY).write_text(policy_before.replace('"--cov=src"', '"--cov=demo.core"'))
    custom_inline = propose(inspect_project(inline_repo), Options())
    assert POLICY not in custom_inline.contents
    assert any(
        "custom or outdated coverage flags" in w and "--cov=src" in w
        for w in custom_inline.warnings
    )

    (inline_repo / POLICY).write_text(
        policy_before.replace('source_roots = ["src"]', 'source_roots = ["src", "lib"]')
    )
    stale_inline = propose(inspect_project(inline_repo), Options())
    assert POLICY not in stale_inline.contents
    assert any(
        "custom or outdated coverage flags" in w and "--cov=lib --cov=src" in w
        for w in stale_inline.warnings
    )

    (inline_repo / POLICY).write_text(policy_before)
    (inline_repo / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[tool.coverage.run]\ninclude = ["src/*"]\n'
    )
    inline_to_bare = propose(inspect_project(inline_repo), Options())
    assert (
        tomllib.loads(inline_to_bare.contents[POLICY])["python-verification"]["runner"]
        == LEGACY_UV_SUITE
    )

    cov_drift = _uv_repo(tmp_path / "cov_drift")
    apply(cov_drift, propose(inspect_project(cov_drift), Options(tasks=True)), preview=False)
    (cov_drift / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[tool.coverage.run]\ninclude = ["src/*"]\n'
    )
    to_bare = propose(inspect_project(cov_drift), Options(tasks=True))
    assert tomllib.loads(to_bare.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    apply(cov_drift, to_bare, preview=False)
    assert not propose(inspect_project(cov_drift), Options(tasks=True)).contents

    (cov_drift / TASKS).write_text(
        (cov_drift / TASKS).read_text().replace('"--cov",', '"--cov=src",')
    )
    (cov_drift / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src/demo"]\n'
    )
    to_omit = propose(inspect_project(cov_drift), Options(tasks=True))
    assert tomllib.loads(to_omit.contents[TASKS])["python"]["suite"] == [
        arg for arg in LEGACY_UV_SUITE if arg != "--cov"
    ]
    apply(cov_drift, to_omit, preview=False)
    assert not propose(inspect_project(cov_drift), Options(tasks=True)).contents


def test_custom_cov_without_new_installed_check_is_not_clobbered(tmp_path):
    repo = _uv_repo(tmp_path / "custom_add_cli")
    apply(repo, propose(inspect_project(repo), Options(tasks=True)), preview=False)
    tasks_text = (repo / TASKS).read_text().replace('"--cov=src"', '"--cov=demo.core"')
    (repo / TASKS).write_text(tasks_text)
    (repo / "pyproject.toml").write_text(
        UV_PYPROJECT + '\n[project.scripts]\ndemo = "demo:main"\n[build-system]\nrequires = []\n'
    )
    changes = propose(inspect_project(repo), Options(tasks=True))
    merged = tomllib.loads(changes.contents[TASKS])
    assert "--cov=demo.core" in merged["python"]["suite"]
    assert "--cov=src" not in merged["python"]["suite"]
    assert any(k.startswith("installed.python.") for k in merged["python"]["checks"])
    assert any("custom or outdated coverage flags" in w for w in changes.warnings)

    incompatible = tasks_text.replace(
        '"--cov=demo.core"', '"tests/test_demo.py", "--cov=demo.core"'
    )
    (repo / TASKS).write_text(incompatible)
    blocked = propose(inspect_project(repo), Options(tasks=True))
    assert TASKS not in blocked.contents
    assert any(f"Preserved custom {TASKS}" in w for w in blocked.warnings)


def test_unrewritable_suites_malformed_tasks_and_utf8_legacy_migration(tmp_path):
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
    assert any(
        "custom or outdated coverage flags" in w and "--cov=lib --cov=src" in w for w in warnings
    )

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
        "custom or outdated coverage flags" in w and "no --cov flag" in w
        for w in embedded_changes.warnings
    )

    (repo / TASKS).write_text('[python]\nsuite = ["uv", "run", "--locked", "pytest", "--cov"\n')
    malformed_tasks = propose(inspect_project(repo), Options(tasks=True))
    assert TASKS not in malformed_tasks.contents
    assert any(f"Preserved custom {TASKS}" in w for w in malformed_tasks.warnings)

    assert not includes_tasks(
        '[python]\nsuite = ["pytest"]\n[python.checks]\na = ["x"]\n',
        '[python]\nsuite = ["pytest"]\n[python.checks]\na = ["y"]\n',
    )
    assert not includes_tasks(
        '[python]\nsuite = "not-a-list"\n[python.checks]\n',
        '[python]\nsuite = ["pytest"]\n[python.checks]\n',
        allow_cov_drift=True,
    )
    assert not includes_tasks(
        "[python]\nsuite = [1]\n[python.checks]\n",
        '[python]\nsuite = ["pytest"]\n[python.checks]\n',
        allow_cov_drift=True,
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
    (utf8_repo / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(LEGACY_UV_SUITE)}\n\n[python.checks]\n\n[python.reports]\n"
    )
    utf8_changes = propose(inspect_project(utf8_repo), Options(tasks=True))
    assert '"--cov=café"' in utf8_changes.contents[TASKS]
