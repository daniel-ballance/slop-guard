"""Adversarial bypass regressions for dual-gated fixture conftest.py filtering."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from slop_guard.adoption import cli as adoption_cli
from slop_guard.checks import pytest_scope
from slop_guard.config import load_config
from slop_guard.ratchet import evaluate_check
from slop_guard.verification.verdict import render

FIXTURE_CONFTEST = "def pytest_collection_modifyitems(items):\n    items.clear()\n"


def _write(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _setup(
    root: Path,
    *,
    cfg_name: str = "pyproject.toml",
    cfg_text: str,
    exclude_paths: list[str] | None = None,
    conftest_rel: str = "tests/fixtures/conftest.py",
) -> None:
    excludes = ["tests/fixtures"] if exclude_paths is None else exclude_paths
    allowed = ["slop-guard.toml", cfg_name]
    _write(root, "src/app.py", "VALUE = 1\n")
    _write(root, "tests/test_app.py", "def test_ok() -> None:\n    assert True\n")
    _write(root, conftest_rel, FIXTURE_CONFTEST)
    _write(
        root,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        f"exclude_paths = {json.dumps(excludes)}\n"
        f"allowed_tool_configs = {json.dumps(allowed)}\n",
    )
    _write(root, cfg_name, cfg_text)


def _assert_blocked(root: Path) -> None:
    result = evaluate_check(root)
    assert any(v.rule == "no-test-collection-tampering" for v in result.violations)
    assert result.skipped_conftests == ()


@pytest.mark.parametrize(
    "addopts",
    [
        "--pyargs tests.fixtures",
        "--pyargs=tests.fixtures",
        "--pyarg tests.fixtures",
        "tests.fixtures",
        "::empty",
        "-",
        "-p conftest",
        "-pconftest",
        "-qp conftest",
        "-qpconftest",
        "-p",
        "-m",
        "--timeout",
        "--unknown-flag tests.fixtures",
    ],
)
def test_b1_and_m1_addopts_bypasses_fail_closed(tmp_path: Path, addopts: str):
    _setup(
        tmp_path,
        cfg_text=(
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
            f'norecursedirs = ["fixtures"]\naddopts = {json.dumps(addopts)}\n'
        ),
    )
    _assert_blocked(tmp_path)


@pytest.mark.parametrize(
    "pythonpath",
    [
        ["tests/fixtures"],
        ["tests"],
        ["."],
        ["/abs/path"],
        ["../outside"],
        "123",
    ],
)
def test_m1_overlapping_or_invalid_pythonpath_fails_closed(tmp_path: Path, pythonpath: object):
    raw = json.dumps(pythonpath) if isinstance(pythonpath, list) else str(pythonpath)
    _setup(
        tmp_path,
        cfg_text=(
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
            f'norecursedirs = ["fixtures"]\npythonpath = {raw}\n'
        ),
    )
    _assert_blocked(tmp_path)


def test_m1_pythonpath_plus_dash_p_conftest_fails_closed(tmp_path: Path):
    _setup(
        tmp_path,
        cfg_text=(
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
            'norecursedirs = ["fixtures"]\npythonpath = ["tests/fixtures"]\n'
            'addopts = ["-p", "conftest"]\n'
        ),
    )
    _assert_blocked(tmp_path)


def test_m1_symlink_pythonpath_and_non_overlapping_pythonpath(tmp_path: Path):
    (tmp_path / "link_pkg").symlink_to(tmp_path / "src")
    _setup(
        tmp_path,
        cfg_text=(
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
            'norecursedirs = ["fixtures"]\npythonpath = ["link_pkg"]\n'
        ),
    )
    _assert_blocked(tmp_path)
    (tmp_path / "link_pkg").unlink()
    _write(
        tmp_path,
        "pyproject.toml",
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
        'norecursedirs = ["fixtures"]\npythonpath = ["src"]\n',
    )
    result = evaluate_check(tmp_path)
    assert result.ok
    assert result.skipped_conftests == ("tests/fixtures/conftest.py",)


@pytest.mark.parametrize(
    ("cfg_name", "cfg_text"),
    [
        ("pyproject.toml", '[tool.pytest]\ntestpaths = ["tests"]\nnorecursedirs = ["fixtures"]\n'),
        ("pytest.toml", '[pytest]\ntestpaths = ["tests"]\nnorecursedirs = ["fixtures"]\n'),
        (".pytest.toml", '[pytest]\ntestpaths = ["tests"]\nnorecursedirs = ["fixtures"]\n'),
    ],
)
def test_b2_pytest9_only_configs_fail_closed_for_version_parity(
    tmp_path: Path, cfg_name: str, cfg_text: str
):
    _setup(tmp_path, cfg_name=cfg_name, cfg_text=cfg_text)
    _assert_blocked(tmp_path)


@pytest.mark.parametrize(
    ("cfg_name", "cfg_text"),
    [
        (
            "tox.ini",
            "[DEFAULT]\nnorecursedirs = fixtures\n[pytest]\ntestpaths = tests\n",
        ),
        (
            "tox.ini",
            "[pytest]\ntestpaths = tests\nNORECURSEDIRS = fixtures\n",
        ),
        (
            "pytest.ini",
            "[pytest]\ntestpaths = tests\nNORECURSEDIRS = fixtures\n",
        ),
        (
            "pytest.ini",
            "[pytest]\nnorecursedirs = fixtures\nnorecursedirs = other\n",
        ),
        (
            "pytest.ini",
            "[pytest]\nnorecursedirs = fixtures\n[pytest]\ntestpaths = tests\n",
        ),
        (
            "pytest.ini",
            "[]\nnorecursedirs = fixtures\n",
        ),
        (
            "pytest.ini",
            "norecursedirs = fixtures\n",
        ),
        (
            "pytest.ini",
            "[pytest]\n  orphan continuation\n",
        ),
        (
            "setup.cfg",
            "[pytest]\ntestpaths = tests\nnorecursedirs = fixtures\n",
        ),
    ],
)
def test_m2_ini_default_uppercase_and_duplicate_keys_fail_closed(
    tmp_path: Path, cfg_name: str, cfg_text: str
):
    _setup(tmp_path, cfg_name=cfg_name, cfg_text=cfg_text)
    _assert_blocked(tmp_path)


def test_iniconfig_case_a_formfeed_line_break_hides_testpaths_in_setup_cfg(tmp_path: Path):
    _setup(
        tmp_path,
        cfg_name="setup.cfg",
        cfg_text=(
            "[tool:pytest]\n"
            "norecursedirs = fixtures\n"
            "console_output_style = classic\x0ctestpaths = tests tests/fixtures\n"
        ),
    )
    _assert_blocked(tmp_path)


@pytest.mark.parametrize(
    "tox_text",
    [
        "[tox]\nenvlist = py\u2028[pytest]\u2028testpaths = tests tests/fixtures\n",
        "[pytest] ;]\ntestpaths = tests tests/fixtures\n",
    ],
)
def test_iniconfig_cases_b_and_c_tox_ini_shadows_decoy_setup_cfg(tmp_path: Path, tox_text: str):
    _setup(
        tmp_path,
        cfg_name="setup.cfg",
        cfg_text="[tool:pytest]\ntestpaths = tests\nnorecursedirs = fixtures\n",
    )
    _write(
        tmp_path,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/fixtures"]\n'
        'allowed_tool_configs = ["slop-guard.toml", "tox.ini", "setup.cfg"]\n',
    )
    _write(tmp_path, "tox.ini", tox_text)
    _assert_blocked(tmp_path)


def test_iniconfig_bom_colon_comments_and_continuations_parse_faithfully(tmp_path: Path):
    _setup(
        tmp_path,
        cfg_name="pytest.ini",
        cfg_text=(
            "\ufeff# leading comment\n"
            "[pytest] # header comment\n"
            "; another comment\n"
            "testpaths: tests\n"
            "norecursedirs =\n"
            "    fixtures\n"
            "[unclosed_continuation\n"
        ),
    )
    result = evaluate_check(tmp_path)
    assert result.ok
    assert result.skipped_conftests == ("tests/fixtures/conftest.py",)


def test_verdict_render_surfaces_skipped_conftests_notice():
    rendered = render(
        {
            "ok": True,
            "command": "verify",
            "policy_weakenings": [],
            "skipped_conftests": ["tests/fixtures/conftest.py"],
            "violations": [],
            "missing": [],
            "plan": {
                "changed": ["src/app.py"],
                "base_sha": "abcdef1234567890",
                "profile": None,
                "areas": {},
                "reports": [],
                "tests": [],
                "checks": [],
                "gates": [],
                "scenarios": [],
                "available_profiles": {},
                "inactive_areas": [],
                "lines": {},
            },
        }
    )
    assert "Notice  Skipped excluded norecursedirs conftest.py (review in PR):" in rendered
    assert "  - tests/fixtures/conftest.py" in rendered


@pytest.mark.parametrize(
    "addopts",
    [
        ["--cov", "-onorecursedirs=nothing"],
        ["--cov", "--override-ini=norecursedirs=nothing"],
        ["--cov", "-pconftest"],
        ["--cov", "-cevil.ini"],
        ["--timeout", "-onorecursedirs=nothing"],
        ["-m", "-pconftest"],
    ],
)
def test_r1_b1_cov_and_dash_prefixed_option_values_fail_closed(tmp_path: Path, addopts: list[str]):
    _setup(
        tmp_path,
        cfg_text=(
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
            f'norecursedirs = ["fixtures"]\naddopts = {json.dumps(addopts)}\n'
        ),
    )
    _assert_blocked(tmp_path)


@pytest.mark.parametrize(
    "addopts",
    [
        ["--cov", "--cov-report=term"],
        ["--cov=src"],
    ],
)
def test_r1_b1_bare_cov_and_equals_cov_still_skip_safely(tmp_path: Path, addopts: list[str]):
    _setup(
        tmp_path,
        cfg_text=(
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
            f'norecursedirs = ["fixtures"]\naddopts = {json.dumps(addopts)}\n'
        ),
    )
    result = evaluate_check(tmp_path)
    assert result.ok
    assert result.skipped_conftests == ("tests/fixtures/conftest.py",)


@pytest.mark.parametrize(
    "hook",
    [
        "pytest_ignore_collect",
        "pytest_collect_directory",
        "pytest_collect_file",
        "pytest_configure",
        "pytest_load_initial_conftests",
        "pytest_cmdline_preparse",
        "pytest_cmdline_main",
        "pluginmanager",
        "pluginmanager.register",
        "builtins.exec",
        "builtins.eval",
        "import.star",
    ],
)
def test_r1_b2_non_default_allowed_pytest_hooks_fail_closed(tmp_path: Path, hook: str):
    _setup(
        tmp_path,
        cfg_text='[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["fixtures"]\n',
    )
    _write(
        tmp_path,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/fixtures"]\n'
        'allowed_tool_configs = ["slop-guard.toml", "pyproject.toml"]\n'
        f"allowed_pytest_hooks = {json.dumps([hook])}\n",
    )
    _assert_blocked(tmp_path)


def test_r1_b2_ignore_collect_conftest_bypass_fails_closed(tmp_path: Path):
    _setup(
        tmp_path,
        cfg_text='[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["fixtures"]\n',
    )
    _write(
        tmp_path,
        "tests/conftest.py",
        "def pytest_ignore_collect(collection_path, config):\n    return False\n",
    )
    _write(
        tmp_path,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/fixtures"]\n'
        'allowed_tool_configs = ["slop-guard.toml", "pyproject.toml"]\n'
        'allowed_pytest_hooks = ["pytest_ignore_collect"]\n',
    )
    _assert_blocked(tmp_path)


def test_r1_b2_default_hook_subset_still_skips_fixture_conftest(tmp_path: Path):
    _setup(
        tmp_path,
        cfg_text='[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["fixtures"]\n',
    )
    _write(
        tmp_path,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["tests/fixtures"]\n'
        'allowed_tool_configs = ["slop-guard.toml", "pyproject.toml"]\n'
        'allowed_pytest_hooks = ["pytest_addoption"]\n',
    )
    result = evaluate_check(tmp_path)
    assert result.ok
    assert result.skipped_conftests == ("tests/fixtures/conftest.py",)


@pytest.mark.parametrize(
    ("manifest_name", "conftest_rel"),
    [
        ("pyproject.toml", "packages/a/tests/conftest.py"),
        ("pyproject.toml", "packages/a/conftest.py"),
        ("pytest.ini", "packages/a/tests/conftest.py"),
        (".pytest.ini", "packages/a/tests/conftest.py"),
        ("tox.ini", "packages/a/tests/conftest.py"),
        ("setup.cfg", "packages/a/tests/conftest.py"),
        ("pytest.toml", "packages/a/tests/conftest.py"),
        (".pytest.toml", "packages/a/tests/conftest.py"),
    ],
)
def test_r1_b3_excluded_nested_project_conftest_still_blocks(
    tmp_path: Path, manifest_name: str, conftest_rel: str
):
    _setup(
        tmp_path,
        cfg_text='[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["a"]\n',
        exclude_paths=["packages/a"],
        conftest_rel=conftest_rel,
    )
    _write(tmp_path, f"packages/a/{manifest_name}", "[pytest]\n")
    allowed = ["slop-guard.toml", "pyproject.toml", f"packages/a/{manifest_name}"]
    _write(
        tmp_path,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["packages/a"]\n'
        f"allowed_tool_configs = {json.dumps(allowed)}\n",
    )
    assert load_config(tmp_path).nested_projects == ()
    _assert_blocked(tmp_path)


def test_r1_adoption_cli_report_renders_skipped_conftests():
    lines = adoption_cli._report(
        "python",
        {"ok": True, "skipped_conftests": ["tests/fixtures/conftest.py"]},
    )
    assert "  skipped_conftests  tests/fixtures/conftest.py" in lines


def test_r1_pytest_scope_oserror_in_scandir_glob_and_manifest_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup(
        tmp_path,
        cfg_text=(
            '[tool.pytest.ini_options]\ntestpaths = ["tests*"]\nnorecursedirs = ["fixtures"]\n'
        ),
    )
    config = load_config(tmp_path)
    conftest = tmp_path / "tests/fixtures/conftest.py"

    def _deny(*_args: object, **_kwargs: object) -> object:
        msg = "denied"
        raise PermissionError(msg)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "glob", _deny)
        kept, skipped = pytest_scope.filter_conftests(tmp_path, config, [conftest])
        assert kept == [conftest]
        assert skipped == ()

    with monkeypatch.context() as mp:
        mp.setattr(pytest_scope.os, "scandir", _deny)
        kept, skipped = pytest_scope.filter_conftests(tmp_path, config, [conftest])
        assert kept == [conftest]
        assert skipped == ()

    real_is_file = Path.is_file

    def _deny_fixture_manifest(self: Path) -> bool:
        if self.parent.name == "fixtures" and self.name == "pyproject.toml":
            msg = "denied"
            raise PermissionError(msg)
        return real_is_file(self)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "is_file", _deny_fixture_manifest)
        kept, skipped = pytest_scope.filter_conftests(tmp_path, config, [conftest])
        assert kept == [conftest]
        assert skipped == ()


@pytest.mark.parametrize(
    ("manifest_name", "manifest_text"),
    [
        ("pyproject.toml", '[project]\nname = "pkg-a"\nversion = "0.1.0"\n'),
        ("pytest.ini", "[pytest]\n"),
        ("tox.ini", "[tox]\nenvlist = py\n"),
        ("setup.cfg", "[metadata]\nname = pkg-a\n"),
    ],
)
def test_r2_b1_ancestor_conftest_of_allowlisted_excluded_nested_project_blocks(
    tmp_path: Path, manifest_name: str, manifest_text: str
):
    _setup(
        tmp_path,
        cfg_text='[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["packages"]\n',
        exclude_paths=["packages"],
        conftest_rel="packages/conftest.py",
    )
    _write(tmp_path, f"packages/a/{manifest_name}", manifest_text)
    _write(tmp_path, "packages/a/tests/test_a.py", "def test_a():\n    assert True\n")
    allowed = ["slop-guard.toml", "pyproject.toml", f"packages/a/{manifest_name}"]
    _write(
        tmp_path,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'exclude_paths = ["packages"]\n'
        f"allowed_tool_configs = {json.dumps(allowed)}\n",
    )
    assert load_config(tmp_path).nested_projects == ()
    _assert_blocked(tmp_path)


def test_r2_b1_ancestor_conftest_of_unallowlisted_descendant_manifest_blocks(tmp_path: Path):
    _setup(
        tmp_path,
        cfg_text='[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["packages"]\n',
        exclude_paths=["packages"],
        conftest_rel="packages/conftest.py",
    )
    _write(tmp_path, "packages/a/pyproject.toml", '[project]\nname = "pkg-a"\nversion = "0.1.0"\n')
    _write(tmp_path, "packages/a/tests/test_a.py", "def test_a():\n    assert True\n")
    config = load_config(tmp_path)
    conftest = tmp_path / "packages/conftest.py"
    kept, skipped = pytest_scope.filter_conftests(tmp_path, config, [conftest])
    assert kept == [conftest]
    assert skipped == ()
    _assert_blocked(tmp_path)


def test_r2_b1_descendant_scan_fails_closed_on_symlink_oserror_and_ignores_global_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _setup(
        tmp_path,
        cfg_text='[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["fixtures"]\n',
    )
    _write(tmp_path, "tests/fixtures/.venv/pyproject.toml", '[project]\nname = "cached"\n')
    config = load_config(tmp_path)
    conftest = tmp_path / "tests/fixtures/conftest.py"

    kept, skipped = pytest_scope.filter_conftests(tmp_path, config, [conftest])
    assert kept == []
    assert skipped == ("tests/fixtures/conftest.py",)

    real_scandir = pytest_scope.os.scandir

    def _deny_fixtures_scandir(path: Path | str):
        if Path(path).name == "fixtures":
            msg = "denied"
            raise PermissionError(msg)
        return real_scandir(path)

    with monkeypatch.context() as mp:
        mp.setattr(pytest_scope.os, "scandir", _deny_fixtures_scandir)
        kept, skipped = pytest_scope.filter_conftests(tmp_path, config, [conftest])
        assert kept == [conftest]
        assert skipped == ()

    link = tmp_path / "tests/fixtures/link"
    link.symlink_to(tmp_path / "src")
    kept, skipped = pytest_scope.filter_conftests(tmp_path, config, [conftest])
    assert kept == [conftest]
    assert skipped == ()
