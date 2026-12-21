"""Adversarial bypass regressions for dual-gated fixture conftest.py filtering."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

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
