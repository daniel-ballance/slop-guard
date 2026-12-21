"""Coverage-config detection, addopts handling, preview-root wiring, and workloads review."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from slop_guard.adoption import setup, workloads
from slop_guard.adoption.coverage_config import coverage_mode
from slop_guard.adoption.coverage_scope import omit_bare_cov, preview_roots
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.setup import TASKS, Options, apply, propose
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


def _uv_repo(root: Path, *, manifest: str = UV_PYPROJECT) -> Path:
    (root / "src/pkg").mkdir(parents=True)
    (root / "src/pkg/__init__.py").write_text("VALUE = 1\n")
    (root / "tests").mkdir()
    (root / "tests/test_pkg.py").write_text("def test_ok():\n    assert True\n")
    (root / "pyproject.toml").write_text(manifest)
    (root / "uv.lock").write_text(UV_LOCK)
    return root


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(("COV_", "COVERAGE_"))}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("source", '["src"]'),
        ("source_pkgs", '["pkg"]'),
        ("source_dirs", '["src"]'),
        ("include", '["src/*"]'),
    ],
)
def test_pyproject_coverage_run_keys_keep_bare_cov_without_migrating_or_warning(
    tmp_path, key, value
):
    repo = _uv_repo(
        tmp_path / key,
        manifest=UV_PYPROJECT + f"\n[tool.coverage.run]\n{key} = {value}\n",
    )
    changes = propose(inspect_project(repo), Options(tasks=True))
    assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    assert not any("bare --cov" in w for w in changes.warnings)

    apply(repo, changes, preview=False)
    repeat = propose(inspect_project(repo), Options(tasks=True))
    assert not repeat.contents
    assert not repeat.warnings

    inline = _uv_repo(
        tmp_path / f"{key}_inline",
        manifest=UV_PYPROJECT + f"\n[tool.coverage.run]\n{key} = {value}\n",
    )
    (inline / POLICY).write_text(
        f"[python-verification]\nrunner = {json.dumps(LEGACY_UV_SUITE)}\n"
        '[python]\nsource_roots = ["src"]\n'
    )
    inline_changes = propose(inspect_project(inline), Options())
    assert POLICY not in inline_changes.contents
    assert not any("bare --cov" in w for w in inline_changes.warnings)


def test_external_coverage_ini_files_respect_sections(tmp_path):
    for label, name, content in (
        ("coveragerc_run", ".coveragerc", "[run]\nsource = src\n"),
        ("coveragerc_cov_run", ".coveragerc", "[coverage:run]\ninclude = src/*\n"),
        ("setup_cfg", "setup.cfg", "[coverage:run]\nsource = src\n"),
        ("tox_ini", "tox.ini", "[coverage:run]\nsource = src\n"),
    ):
        repo = _uv_repo(tmp_path / label)
        (repo / name).write_text(content)
        changes = propose(inspect_project(repo), Options(tasks=True))
        assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
        assert not any("Preserved bare --cov for" in w for w in changes.warnings)

    flake8_only = _uv_repo(tmp_path / "flake8_only")
    (flake8_only / "setup.cfg").write_text("[flake8]\nmax-line-length = 100\n")
    scoped = propose(inspect_project(flake8_only), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(scoped.contents[TASKS])["python"]["suite"]

    report_only = _uv_repo(tmp_path / "report_only")
    (report_only / ".coveragerc").write_text("[report]\nshow_missing = true\n")
    scoped_rc = propose(inspect_project(report_only), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(scoped_rc.contents[TASKS])["python"]["suite"]

    for label, filename, content in (
        ("unscoped_rc", ".coveragerc", "[run]\nbranch = true\n"),
        ("unscoped_setup_cfg", "setup.cfg", "[coverage:run]\nbranch = true\n"),
    ):
        repo = _uv_repo(tmp_path / label)
        (repo / filename).write_text(content)
        changes = propose(inspect_project(repo), Options(tasks=True))
        assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
        assert any("Preserved bare --cov for" in w and filename in w for w in changes.warnings)


@pytest.mark.parametrize(
    ("label", "extra_pyproject", "extra_file"),
    [
        ("bad_coveragerc", "", (".coveragerc", "not_a_section = 1\n")),
        ("bad_setup_cfg", "", ("setup.cfg", "broken_header\n")),
        ("bad_tox_ini", "", ("tox.ini", "[pytest\naddopts = -q\n")),
        ("bad_pytest_ini", "", ("pytest.ini", "orphan = true\n")),
        ("non_dict_coverage", '\n[tool]\ncoverage = "bad"\n', None),
        ("non_dict_coverage_run", '\n[tool.coverage]\nrun = "bad"\n', None),
        ("non_dict_pytest", '\n[tool]\npytest = "bad"\n', None),
        ("non_dict_ini_options", '\n[tool.pytest]\nini_options = "bad"\n', None),
        ("unclosed_addopts", '\n[tool.pytest.ini_options]\naddopts = "--cov=\'unclosed"\n', None),
        ("int_addopts", "\n[tool.pytest.ini_options]\naddopts = 123\n", None),
        ("bad_list_addopts", '\n[tool.pytest.ini_options]\naddopts = ["--cov", 1]\n', None),
        ("unclosed_ini_addopts", "", ("pytest.ini", '[pytest]\naddopts = "--cov\n')),
    ],
)
def test_malformed_coverage_and_pytest_configs_warn_and_keep_bare_cov(
    tmp_path, label, extra_pyproject, extra_file
):
    repo = _uv_repo(tmp_path / label, manifest=UV_PYPROJECT + extra_pyproject)
    if extra_file is not None:
        (repo / extra_file[0]).write_text(extra_file[1])
    changes = propose(inspect_project(repo), Options(tasks=True))
    assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    assert any("preserving bare --cov" in w for w in changes.warnings)


@pytest.mark.parametrize(
    ("label", "extra_pyproject", "extra_file"),
    [
        ("list_eq", '\n[tool.pytest.ini_options]\naddopts = ["--cov=src/pkg"]\n', None),
        ("str_eq", '\n[tool.pytest.ini_options]\naddopts = "-q --cov=src/pkg"\n', None),
        ("two_token", '\n[tool.pytest.ini_options]\naddopts = ["--cov", "src/pkg"]\n', None),
        ("tool_pytest", '\n[tool.pytest]\naddopts = ["--cov=src/pkg"]\n', None),
        ("pytest_ini", "", ("pytest.ini", "[pytest]\naddopts = --cov=src/pkg\n")),
        ("tox_ini", "", ("tox.ini", "[pytest]\naddopts = --cov src/pkg\n")),
        ("setup_cfg", "", ("setup.cfg", "[tool:pytest]\naddopts = --cov=src/pkg\n")),
    ],
)
def test_scoped_addopts_omits_cov_and_migrates_legacy_runners(
    tmp_path, label, extra_pyproject, extra_file
):
    repo = _uv_repo(tmp_path / label, manifest=UV_PYPROJECT + extra_pyproject)
    if extra_file is not None:
        (repo / extra_file[0]).write_text(extra_file[1])
    expected = omit_bare_cov(LEGACY_UV_SUITE)
    changes = propose(inspect_project(repo), Options(tasks=True))
    assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == expected
    assert "--cov" not in expected
    apply(repo, changes, preview=False)
    assert not propose(inspect_project(repo), Options(tasks=True)).contents

    (repo / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(LEGACY_UV_SUITE)}\n\n[python.checks]\n\n[python.reports]\n"
    )
    migrated = propose(inspect_project(repo), Options())
    assert tomllib.loads(migrated.contents[TASKS])["python"]["suite"] == expected

    custom = [*LEGACY_UV_SUITE[:4], "-q", *LEGACY_UV_SUITE[4:]]
    (repo / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(custom)}\n\n[python.checks]\n\n[python.reports]\n"
    )
    warned = propose(inspect_project(repo), Options())
    assert TASKS not in warned.contents
    assert any("Remove bare --cov" in w for w in warned.warnings)


def test_scoped_addopts_migrates_legacy_inline_runner(tmp_path):
    repo = _uv_repo(
        tmp_path / "inline_omit",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src/pkg"]\n',
    )
    (repo / POLICY).write_text(
        f"[python-verification]\nrunner = {json.dumps(LEGACY_UV_SUITE)}\n"
        '[python]\nsource_roots = ["src"]\n'
    )
    changes = propose(inspect_project(repo), Options())
    assert tomllib.loads(changes.contents[POLICY])["python-verification"][
        "runner"
    ] == omit_bare_cov(LEGACY_UV_SUITE)


def test_addopts_cov_config_keeps_bare_and_bare_addopts_warns_and_scopes(tmp_path):
    for label, opts in (
        ("eq", '["--cov-config=custom.rc"]'),
        ("two_tok", '["--cov-config", "custom.rc"]'),
    ):
        repo = _uv_repo(
            tmp_path / label,
            manifest=UV_PYPROJECT + f"\n[tool.pytest.ini_options]\naddopts = {opts}\n",
        )
        changes = propose(inspect_project(repo), Options(tasks=True))
        assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
        assert any("--cov-config" in w for w in changes.warnings)

    bare_repo = _uv_repo(
        tmp_path / "bare_addopts",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov", "-q"]\n',
    )
    bare_changes = propose(inspect_project(bare_repo), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(bare_changes.contents[TASKS])["python"]["suite"]
    bare_warnings = [w for w in bare_changes.warnings if "Pytest addopts sets unscoped --cov" in w]
    assert len(bare_warnings) == 1
    assert coverage_mode(inspect_project(bare_repo)) == "scoped"


def test_real_pytest_with_include_filterwarnings_error_and_scoped_addopts(tmp_path):
    env = _clean_env()
    inc_repo = _uv_repo(
        tmp_path / "inc_repo",
        manifest=(
            UV_PYPROJECT
            + '\n[tool.pytest.ini_options]\npythonpath = ["src"]\nfilterwarnings = ["error"]\n'
            + '\n[tool.coverage.run]\ninclude = ["src/*"]\n'
        ),
    )
    (inc_repo / "src/pkg/__init__.py").write_text("def greet() -> str:\n    return 'hi'\n")
    (inc_repo / "tests/test_pkg.py").write_text(
        "import pkg\n\ndef test_g():\n    assert pkg.greet() == 'hi'\n"
    )
    inc_suite = tomllib.loads(
        propose(inspect_project(inc_repo), Options(tasks=True)).contents[TASKS]
    )["python"]["suite"]
    assert "--cov" in inc_suite
    inc_ev = tmp_path / "inc_ev"
    inc_ev.mkdir()
    inc_args = [
        a.replace("{evidence}", str(inc_ev)) for a in inc_suite[inc_suite.index("pytest") + 1 :]
    ]
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *inc_args], cwd=inc_repo, env=env, check=True
    )
    inc_errors, _ = check_coverage(
        inc_repo,
        (inc_ev / "coverage.info").read_text(),
        {"src/pkg/__init__.py": [[1, 2]]},
        branches=False,
    )
    assert inc_errors == []

    opt_repo = _uv_repo(
        tmp_path / "opt_repo",
        manifest=(
            UV_PYPROJECT
            + '\n[tool.pytest.ini_options]\npythonpath = ["src"]\naddopts = ["--cov=src/pkg"]\n'
            + '\n[tool.coverage.run]\npatch = ["subprocess"]\n'
        ),
    )
    (opt_repo / "src/pkg/__init__.py").write_text("def greet() -> str:\n    return 'ok'\n")
    (opt_repo / "tests/test_pkg.py").write_text(
        "import subprocess, sys, pkg\n\n"
        "def test_sub(tmp_path):\n"
        "    s = tmp_path / 'tmp_script.py'\n"
        "    s.write_text('assert 1 + 1 == 2\\n')\n"
        "    subprocess.run([sys.executable, str(s)], check=True)\n"
        "    assert pkg.greet() == 'ok'\n"
    )
    opt_suite = tomllib.loads(
        propose(inspect_project(opt_repo), Options(tasks=True)).contents[TASKS]
    )["python"]["suite"]
    assert "--cov" not in opt_suite
    opt_ev = tmp_path / "opt_ev"
    opt_ev.mkdir()
    opt_args = [
        a.replace("{evidence}", str(opt_ev)) for a in opt_suite[opt_suite.index("pytest") + 1 :]
    ]
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *opt_args], cwd=opt_repo, env=env, check=True
    )
    opt_lcov = (opt_ev / "coverage.info").read_text()
    assert "tmp_script.py" not in opt_lcov
    opt_errors, _ = check_coverage(
        opt_repo, opt_lcov, {"src/pkg/__init__.py": [[1, 2]]}, branches=False
    )
    assert opt_errors == []


def test_workloads_review_recognizes_scoped_and_omitted_cov_suites(tmp_path):
    repo = _uv_repo(tmp_path / "wl")
    project = inspect_project(repo)
    plan = {"engine": "python", "checks": ["adoption.extra"], "reports": []}
    times = {"suite": 2.0, "check.adoption.extra": 1.0}
    for suite in (
        [
            "uv",
            "run",
            "--locked",
            "pytest",
            "--cov=src",
            "--cov-report=lcov:{evidence}/coverage.info",
            "--junitxml={evidence}/junit.xml",
        ],
        omit_bare_cov(LEGACY_UV_SUITE),
    ):
        tasks = {
            "suite": suite,
            "checks": {"adoption.extra": ["uv", "run", "--locked", "pytest", "tests/test_pkg.py"]},
            "reports": {},
        }
        rows = workloads.review(project, plan, tasks, {}, times)
        assert any(row["reason"] == "same test runner as full suite" for row in rows)


def test_configure_uses_previewed_source_roots_before_tasks(tmp_path, monkeypatch):
    assert preview_roots("") is None
    assert preview_roots('[ts]\nsource_roots = ["src"]\n') is None
    assert preview_roots('[python]\nsource_roots = ["custom"]\n') == ["custom"]

    repo = _uv_repo(tmp_path / "preview_roots")

    def fake_invoke(engine, root, command, *args):
        return 0, {
            "actions": [
                {
                    "content": '[python]\nsource_roots = ["custom_app"]\n',
                }
            ],
            "warnings": [],
        }

    monkeypatch.setattr(setup, "invoke", fake_invoke)
    changes = propose(inspect_project(repo), Options(tasks=True))
    suite = tomllib.loads(changes.contents[TASKS])["python"]["suite"]
    assert "--cov=custom_app" in suite


def test_pytest_config_precedence_uses_first_active_file(tmp_path):
    empty_ini = _uv_repo(
        tmp_path / "empty_pytest_ini",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src"]\n',
    )
    (empty_ini / "pytest.ini").write_text("[pytest]\n")
    changes = propose(inspect_project(empty_ini), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(changes.contents[TASKS])["python"]["suite"]

    ini_plus_cov = _uv_repo(tmp_path / "ini_plus_setup_cov")
    (ini_plus_cov / "pytest.ini").write_text("[pytest]\n")
    (ini_plus_cov / "setup.cfg").write_text("[coverage:run]\nsource = src\n")
    changes = propose(inspect_project(ini_plus_cov), Options(tasks=True))
    assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE

    ini_plus_bad_cov = _uv_repo(tmp_path / "ini_plus_bad_setup_cov")
    (ini_plus_bad_cov / "pytest.ini").write_text("[pytest]\n")
    (ini_plus_bad_cov / "setup.cfg").write_text("broken_header\n")
    bad_changes = propose(inspect_project(ini_plus_bad_cov), Options(tasks=True))
    assert tomllib.loads(bad_changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    assert any("Could not parse setup.cfg" in w for w in bad_changes.warnings)

    py_wins = _uv_repo(
        tmp_path / "pyproject_wins",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\npythonpath = ["src"]\n',
    )
    (py_wins / "tox.ini").write_text("[pytest]\naddopts = --cov=src\n")
    changes = propose(inspect_project(py_wins), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(changes.contents[TASKS])["python"]["suite"]

    py_table_wins = _uv_repo(
        tmp_path / "pyproject_table_wins",
        manifest=UV_PYPROJECT + '\n[tool.pytest]\nminversion = "9.0"\n',
    )
    (py_table_wins / "setup.cfg").write_text("[tool:pytest]\naddopts = --cov=src\n")
    changes = propose(inspect_project(py_table_wins), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(changes.contents[TASKS])["python"]["suite"]

    tox_wins = _uv_repo(tmp_path / "tox_wins")
    (tox_wins / "tox.ini").write_text("[pytest]\nminversion = 8.0\n")
    (tox_wins / "setup.cfg").write_text("[tool:pytest]\naddopts = --cov=src\n")
    changes = propose(inspect_project(tox_wins), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(changes.contents[TASKS])["python"]["suite"]

    tox_no_pytest = _uv_repo(tmp_path / "tox_no_pytest")
    (tox_no_pytest / "tox.ini").write_text("[tox]\nenvlist = py312\n")
    (tox_no_pytest / "setup.cfg").write_text("[tool:pytest]\naddopts = --cov=src/pkg\n")
    changes = propose(inspect_project(tox_no_pytest), Options(tasks=True))
    assert tomllib.loads(changes.contents[TASKS])["python"]["suite"] == omit_bare_cov(
        LEGACY_UV_SUITE
    )


def test_pytest_toml_precedence_and_ini_default_isolation(tmp_path):
    empty_toml = _uv_repo(
        tmp_path / "empty_pytest_toml",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src"]\n',
    )
    (empty_toml / "pytest.toml").write_text("")
    changes = propose(inspect_project(empty_toml), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(changes.contents[TASKS])["python"]["suite"]

    no_addopts_toml = _uv_repo(
        tmp_path / "no_addopts_pytest_toml",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src"]\n',
    )
    (no_addopts_toml / "pytest.toml").write_text('[pytest]\nminversion = "9.0"\n')
    no_addopts_changes = propose(inspect_project(no_addopts_toml), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(no_addopts_changes.contents[TASKS])["python"]["suite"]

    for label, filename in (("pytest_toml", "pytest.toml"), ("dot_pytest_toml", ".pytest.toml")):
        repo = _uv_repo(tmp_path / label)
        (repo / filename).write_text('[pytest]\naddopts = ["--cov=src/pkg"]\n')
        scoped_changes = propose(inspect_project(repo), Options(tasks=True))
        assert tomllib.loads(scoped_changes.contents[TASKS])["python"]["suite"] == omit_bare_cov(
            LEGACY_UV_SUITE
        )

    bad_toml = _uv_repo(tmp_path / "bad_pytest_toml")
    (bad_toml / "pytest.toml").write_text("[pytest\naddopts = 1\n")
    bad_changes = propose(inspect_project(bad_toml), Options(tasks=True))
    assert tomllib.loads(bad_changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    assert any("Could not parse pytest.toml" in w for w in bad_changes.warnings)

    non_dict = _uv_repo(tmp_path / "non_dict_pytest_toml")
    (non_dict / "pytest.toml").write_text('pytest = "bad"\n')
    non_dict_changes = propose(inspect_project(non_dict), Options(tasks=True))
    assert tomllib.loads(non_dict_changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    assert any("Invalid [pytest] in pytest.toml" in w for w in non_dict_changes.warnings)

    default_ini = _uv_repo(tmp_path / "ini_default_not_inherited")
    (default_ini / "pytest.ini").write_text("[DEFAULT]\naddopts = --cov=src\n\n[pytest]\n")
    default_changes = propose(inspect_project(default_ini), Options(tasks=True))
    assert "--cov=src" in tomllib.loads(default_changes.contents[TASKS])["python"]["suite"]

    default_cov = _uv_repo(tmp_path / "coveragerc_default_not_inherited")
    (default_cov / ".coveragerc").write_text("[DEFAULT]\nsource = src\n\n[run]\nbranch = true\n")
    default_cov_changes = propose(inspect_project(default_cov), Options(tasks=True))
    assert tomllib.loads(default_cov_changes.contents[TASKS])["python"]["suite"] == LEGACY_UV_SUITE
    assert any(
        "Preserved bare --cov for .coveragerc [run]" in w for w in default_cov_changes.warnings
    )


def test_addopts_effective_pytest_cov_state_transitions(tmp_path):
    reset_repo = _uv_repo(
        tmp_path / "cov_reset",
        manifest=UV_PYPROJECT
        + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src", "--cov-reset"]\n',
    )
    warnings: list[str] = []
    assert coverage_mode(inspect_project(reset_repo), warnings) == "scoped"
    assert warnings == []

    reset_then_scope = _uv_repo(
        tmp_path / "cov_reset_then_scope",
        manifest=UV_PYPROJECT
        + '\n[tool.pytest.ini_options]\naddopts = ["--cov", "--cov-reset", "--cov=src"]\n',
    )
    warnings = []
    assert coverage_mode(inspect_project(reset_then_scope), warnings) == "omit"
    assert warnings == []

    bare_and_scoped = _uv_repo(
        tmp_path / "bare_and_scoped",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov", "--cov=src"]\n',
    )
    warnings = []
    assert coverage_mode(inspect_project(bare_and_scoped), warnings) == "scoped"
    assert any("Pytest addopts sets unscoped --cov" in w for w in warnings)

    empty_eq = _uv_repo(
        tmp_path / "empty_eq",
        manifest=UV_PYPROJECT + '\n[tool.pytest.ini_options]\naddopts = ["--cov="]\n',
    )
    warnings = []
    assert coverage_mode(inspect_project(empty_eq), warnings) == "scoped"
    assert any("Pytest addopts sets unscoped --cov" in w for w in warnings)

    no_cov = _uv_repo(
        tmp_path / "no_cov",
        manifest=UV_PYPROJECT
        + '\n[tool.pytest.ini_options]\naddopts = ["--cov=src", "--no-cov"]\n',
    )
    warnings = []
    assert coverage_mode(inspect_project(no_cov), warnings) == "scoped"
    assert any("--no-cov" in w for w in warnings)


def test_coverage_py_first_active_file_precedence_and_coveragerc_toml(tmp_path):
    scoped_manifest = UV_PYPROJECT + '\n[tool.coverage.run]\nsource = ["src"]\n'

    for label, content in (
        ("toml_run", '[run]\nsource = ["app"]\n'),
        ("toml_tool_run", '[tool.coverage.run]\nsource = ["app"]\n'),
    ):
        repo = _uv_repo(tmp_path / label)
        (repo / ".coveragerc.toml").write_text(content)
        warnings: list[str] = []
        assert coverage_mode(inspect_project(repo), warnings) == "bare"
        assert warnings == []

    unscoped_toml = _uv_repo(tmp_path / "toml_unscoped")
    (unscoped_toml / ".coveragerc.toml").write_text("[run]\nbranch = true\n")
    warnings = []
    assert coverage_mode(inspect_project(unscoped_toml), warnings) == "bare"
    assert any("Preserved bare --cov for .coveragerc.toml [run]" in w for w in warnings)

    bad_toml = _uv_repo(tmp_path / "toml_bad")
    (bad_toml / ".coveragerc.toml").write_text("[run\nsource = 1\n")
    warnings = []
    assert coverage_mode(inspect_project(bad_toml), warnings) == "bare"
    assert any("Could not parse .coveragerc.toml" in w for w in warnings)

    non_dict_toml = _uv_repo(tmp_path / "toml_non_dict")
    (non_dict_toml / ".coveragerc.toml").write_text('run = "bad"\n')
    warnings = []
    assert coverage_mode(inspect_project(non_dict_toml), warnings) == "bare"
    assert any("Invalid [run] in .coveragerc.toml" in w for w in warnings)

    for label, filename, content in (
        ("toml_report_only", ".coveragerc.toml", "[report]\nshow_missing = true\n"),
        ("rc_report_only", ".coveragerc", "[report]\nshow_missing = true\n"),
        ("setup_cfg_report_only", "setup.cfg", "[coverage:report]\nshow_missing = true\n"),
        ("tox_ini_report_only", "tox.ini", "[coverage:report]\nshow_missing = true\n"),
    ):
        repo = _uv_repo(tmp_path / label, manifest=scoped_manifest)
        (repo / filename).write_text(content)
        warnings = []
        assert coverage_mode(inspect_project(repo), warnings) == "scoped"
        assert warnings == []
