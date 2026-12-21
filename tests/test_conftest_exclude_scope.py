"""Tests and negative bypass probes for dual-gated excluded fixture conftest.py filtering."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from slop_guard.checks.pytest_scope import filter_conftests
from slop_guard.cli import main
from slop_guard.config import load_config
from slop_guard.ratchet import evaluate_check
from slop_guard.scan import existing_controls, scan_repository

FIXTURE_CONFTEST = (
    'collect_ignore = ["broken.py"]\ndef pytest_collection_modifyitems(items):\n    items.clear()\n'
)


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def _policy(
    *,
    exclude_paths: list[str] | None = None,
    allowed_tool_configs: list[str] | None = None,
) -> str:
    lines = ["[python]", 'source_roots = ["src"]', 'test_roots = ["tests"]']
    if exclude_paths is not None:
        lines.append(f"exclude_paths = {json.dumps(exclude_paths)}")
    if allowed_tool_configs is not None:
        lines.append(f"allowed_tool_configs = {json.dumps(allowed_tool_configs)}")
    return "\n".join(lines) + "\n"


def _base_repo(
    root: Path,
    *,
    policy: str,
    pytest_cfg: tuple[str, str] | None = None,
    conftest_rel: str = "tests/validate-fixtures/sample/conftest.py",
) -> Path:
    _write(root, "src/app.py", "def value() -> int:\n    return 1\n")
    _write(root, "tests/test_app.py", "def test_value() -> None:\n    assert 1 == 1\n")
    _write(root, "slop-guard.toml", policy)
    if pytest_cfg is not None:
        _write(root, pytest_cfg[0], pytest_cfg[1])
    _write(root, conftest_rel, FIXTURE_CONFTEST)
    return root


def _assert_tampering_blocked(root: Path) -> None:
    result = evaluate_check(root)
    assert any(v.rule == "no-test-collection-tampering" for v in result.violations)
    assert result.skipped_conftests == ()


@pytest.mark.parametrize(
    "case",
    [
        (
            "pyproject.toml",
            (
                '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
                'norecursedirs = ["*-fixtures"]\n'
                'pythonpath = ["src"]\n'
                'addopts = ["--strict-markers", "--timeout", "30", "-q", "-kcore", '
                '"-m", "not slow", "-p", "no:cacheprovider", "-pno:x", "--"]\n'
            ),
            ["slop-guard.toml", "pyproject.toml"],
            "tests/validate-fixtures/sample/conftest.py",
        ),
        (
            "pytest.ini",
            "[pytest]\ntestpaths = tests\nnorecursedirs = *-fixtures\n",
            ["slop-guard.toml", "pytest.ini"],
            "tests/validate-fixtures/sample/conftest.py",
        ),
        (
            "tox.ini",
            "[pytest]\ntestpaths = tests\nnorecursedirs = tests/validate-fixtures\n",
            ["slop-guard.toml", "tox.ini"],
            "tests/validate-fixtures/conftest.py",
        ),
        (
            "setup.cfg",
            "[tool:pytest]\ntestpaths = tests\nnorecursedirs = *-fixtures\n",
            ["slop-guard.toml", "setup.cfg"],
            "tests/validate-fixtures/sample/conftest.py",
        ),
    ],
)
def test_dual_gated_fixture_conftest_is_skipped_and_noticed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, list[str], str],
):
    cfg_name, cfg_text, allowed, conftest_rel = case
    _base_repo(
        tmp_path,
        policy=_policy(exclude_paths=["tests/validate-fixtures"], allowed_tool_configs=allowed),
        pytest_cfg=(cfg_name, cfg_text),
        conftest_rel=conftest_rel,
    )

    assert main(["check", str(tmp_path)]) == 0
    text_out = capsys.readouterr().out
    assert "Notice  Skipped excluded norecursedirs conftest.py (review in PR):" in text_out
    assert f"  - {conftest_rel}" in text_out

    assert main(["check", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["skipped_conftests"] == [conftest_rel]
    assert existing_controls(tmp_path, load_config(tmp_path)) == ()


def test_pyproject_and_tox_without_pytest_fall_through_to_setup_cfg(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "demo"\n[tool.ruff]\n')
    _write(tmp_path, "tox.ini", "[tox]\nenvlist = py312\n")
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml", "tox.ini", "setup.cfg"],
        ),
        pytest_cfg=(
            "setup.cfg",
            "[tool:pytest]\ntestpaths = ./tests\nnorecursedirs = *-fixtures\n",
        ),
    )
    result = evaluate_check(tmp_path)
    assert result.ok
    assert result.skipped_conftests == ("tests/validate-fixtures/sample/conftest.py",)


def test_default_exclude_build_conftest_still_blocks_without_explicit_exclude(tmp_path: Path):
    _base_repo(
        tmp_path,
        policy=_policy(allowed_tool_configs=["slop-guard.toml", "pyproject.toml"]),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["build"]\n',
        ),
        conftest_rel="build/conftest.py",
    )
    _assert_tampering_blocked(tmp_path)


def test_explicit_exclude_only_or_norecursedirs_only_still_blocks(tmp_path: Path):
    only_exclude = tmp_path / "only_exclude"
    _base_repo(
        only_exclude,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'),
    )
    _assert_tampering_blocked(only_exclude)

    no_pytest_cfg = tmp_path / "no_pytest_cfg"
    _base_repo(
        no_pytest_cfg,
        policy=_policy(exclude_paths=["tests/validate-fixtures"]),
    )
    _assert_tampering_blocked(no_pytest_cfg)

    only_norecurse = tmp_path / "only_norecurse"
    _base_repo(
        only_norecurse,
        policy=_policy(allowed_tool_configs=["slop-guard.toml", "pyproject.toml"]),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
    )
    _assert_tampering_blocked(only_norecurse)


@pytest.mark.parametrize(
    "patterns",
    [
        ["tests/validate-fixtures/"],
        ["", "/tests/validate-fixtures", "tests\\validate-fixtures", "../validate-fixtures"],
        ["tests"],
    ],
)
def test_trailing_slash_invalid_or_testpaths_root_norecursedirs_blocks(
    tmp_path: Path, patterns: list[str]
):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            (
                '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
                f"norecursedirs = {json.dumps(patterns)}\n"
            ),
        ),
    )
    _assert_tampering_blocked(tmp_path)


@pytest.mark.parametrize(
    ("testpaths_line", "exclude_dir", "norecurse", "conftest_rel"),
    [
        (
            'testpaths = ["tests"]\n',
            "tests/test-fixtures",
            ["*-fixtures"],
            "tests/test-fixtures/conftest.py",
        ),
        ("", "TestFixtures", ["*Fixtures"], "TestFixtures/conftest.py"),
    ],
)
def test_bypass1_direct_test_prefixed_child_dir_still_blocks(
    tmp_path: Path, testpaths_line: str, exclude_dir: str, norecurse: list[str], conftest_rel: str
):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=[exclude_dir], allowed_tool_configs=["slop-guard.toml", "pyproject.toml"]
        ),
        pytest_cfg=(
            "pyproject.toml",
            f"[tool.pytest.ini_options]\n{testpaths_line}norecursedirs = {json.dumps(norecurse)}\n",
        ),
        conftest_rel=conftest_rel,
    )
    _assert_tampering_blocked(tmp_path)


@pytest.mark.parametrize(
    "addopts",
    [
        "-o norecursedirs=.git",
        "-onorecursedirs=.git",
        "--override-ini=norecursedirs=.git",
        "-qo norecursedirs=.git",
        "-c other.ini",
        "--config-file=other.ini",
        "--rootdir=.",
        "--confcutdir=tests",
        "-- tests/validate-fixtures",
        "tests/validate-fixtures",
        "tests/validate-fixtures/sample/conftest.py::test_x",
        ".",
        "/abs/path",
        "../outside",
    ],
)
def test_bypass2_dangerous_addopts_fail_closed(tmp_path: Path, addopts: str):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            (
                '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
                f'norecursedirs = ["*-fixtures"]\naddopts = {json.dumps(addopts)}\n'
            ),
        ),
    )
    _assert_tampering_blocked(tmp_path)


@pytest.mark.parametrize(
    "testpaths",
    [
        ["tests/*"],
        ["tests/*/conftest.py"],
        ["tests/**"],
        ["/abs"],
        ["../escape"],
        ["tests\\sub"],
        ["tests/validate-fixtures/sample"],
    ],
)
def test_testpaths_glob_or_invalid_or_descendant_still_blocks(tmp_path: Path, testpaths: list[str]):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            (
                f"[tool.pytest.ini_options]\ntestpaths = {json.dumps(testpaths)}\n"
                'norecursedirs = ["*-fixtures"]\n'
            ),
        ),
        conftest_rel="tests/validate-fixtures/conftest.py",
    )
    _assert_tampering_blocked(tmp_path)


def test_testpaths_dot_and_symlink_handling(tmp_path: Path):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["."]\nnorecursedirs = ["*-fixtures"]\n',
        ),
    )
    assert evaluate_check(tmp_path).ok

    (tmp_path / "tests" / "linked").symlink_to(tmp_path / "src")
    conftest = tmp_path / "tests/validate-fixtures/sample/conftest.py"
    for tp in ('["tests/*"]', '["tests/linked"]'):
        _write(
            tmp_path,
            "pyproject.toml",
            f'[tool.pytest.ini_options]\ntestpaths = {tp}\nnorecursedirs = ["*-fixtures"]\n',
        )
        assert filter_conftests(tmp_path, load_config(tmp_path), [conftest]) == ([conftest], ())


@pytest.mark.parametrize(
    ("pytest_ini_text", "allowed"),
    [
        ("[pytest]\naddopts = -q\n", ["slop-guard.toml", "pyproject.toml", "pytest.ini"]),
        ("[pytest]\nnorecursedirs = *-fixtures\n", ["slop-guard.toml", "pyproject.toml"]),
        ("[other]\nkey = val\n", ["slop-guard.toml", "pyproject.toml", "pytest.ini"]),
    ],
)
def test_competing_pytest_ini_takes_precedence_and_blocks(
    tmp_path: Path, pytest_ini_text: str, allowed: list[str]
):
    _base_repo(
        tmp_path,
        policy=_policy(exclude_paths=["tests/validate-fixtures"], allowed_tool_configs=allowed),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
    )
    _write(tmp_path, "pytest.ini", pytest_ini_text)
    _assert_tampering_blocked(tmp_path)


def test_symlink_pytest_config_fails_closed(tmp_path: Path):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml", "pytest.ini"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
    )
    target = _write(tmp_path, "real.ini", "[pytest]\nnorecursedirs = *-fixtures\n")
    (tmp_path / "pytest.ini").symlink_to(target)
    conftest = tmp_path / "tests/validate-fixtures/sample/conftest.py"
    assert filter_conftests(tmp_path, load_config(tmp_path), [conftest]) == ([conftest], ())


@pytest.mark.parametrize(
    ("cfg_name", "cfg_text"),
    [
        ("pyproject.toml", "[tool.pytest.ini_options\nbroken"),
        ("pyproject.toml", 'tool = "not-a-table"\n'),
        ("pyproject.toml", '[tool]\npytest = "bad"\n'),
        (
            "pyproject.toml",
            (
                '[tool.pytest]\nnorecursedirs = ["*-fixtures"]\n'
                '[tool.pytest.ini_options]\nnorecursedirs = ["*-fixtures"]\n'
            ),
        ),
        ("pyproject.toml", "[tool.pytest.ini_options]\nnorecursedirs = 123\n"),
        ("pyproject.toml", "[tool.pytest.ini_options]\nnorecursedirs = [123]\n"),
        (
            "pyproject.toml",
            (
                '[tool.pytest.ini_options]\nnorecursedirs = ["*-fixtures"]\n'
                'addopts = "\'unterminated"\n'
            ),
        ),
        ("pytest.ini", "not valid ini"),
        (
            "pyproject.toml",
            '[tool.pytest]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
        (
            "pytest.toml",
            '[pytest]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
        (
            ".pytest.toml",
            '[pytest]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
    ],
)
def test_malformed_pytest_configs_fail_closed(tmp_path: Path, cfg_name: str, cfg_text: str):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", cfg_name],
        ),
        pytest_cfg=(cfg_name, cfg_text),
    )
    conftest = tmp_path / "tests/validate-fixtures/sample/conftest.py"
    if cfg_name == "pyproject.toml" and "broken" in cfg_text:
        saved = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
        (tmp_path / "pyproject.toml").unlink()
        cfg = load_config(tmp_path)
        _write(tmp_path, "pyproject.toml", saved)
        assert filter_conftests(tmp_path, cfg, [conftest]) == ([conftest], ())
        return
    _assert_tampering_blocked(tmp_path)


@pytest.mark.parametrize("conftest_rel", ["conftest.py", "tests/conftest.py"])
def test_root_and_tests_conftest_always_block(tmp_path: Path, conftest_rel: str):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["*"]\n',
        ),
        conftest_rel=conftest_rel,
    )
    _assert_tampering_blocked(tmp_path)


def test_nested_project_ancestor_conftest_still_blocks(tmp_path: Path):
    _write(tmp_path, "packages/a/pyproject.toml", '[project]\nname = "a"\nversion = "1.0"\n')
    _write(tmp_path, "packages/a/src/mod.py", "X = 1\n")
    _write(tmp_path, "packages/a/tests/test_mod.py", "def test_m():\n    assert True\n")
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["packages/a/conftest.py"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml", "packages/a/pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["a"]\n',
        ),
        conftest_rel="packages/a/conftest.py",
    )
    _assert_tampering_blocked(tmp_path)


@pytest.mark.parametrize("mode", ["pytest_plugins", "addopts"])
def test_fixture_conftest_loaded_as_plugin_still_blocks_and_is_not_skipped(
    tmp_path: Path, mode: str
):
    addopts_line = (
        'addopts = ["-p", "tests.validate_fixtures.conftest"]\n' if mode == "addopts" else ""
    )
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate_fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["*_fixtures"]\n'
            + addopts_line,
        ),
        conftest_rel="tests/validate_fixtures/conftest.py",
    )
    if mode == "pytest_plugins":
        _write(
            tmp_path,
            "tests/test_app.py",
            'pytest_plugins = ["tests.validate_fixtures.conftest"]\n'
            "def test_value() -> None:\n    assert 1 == 1\n",
        )
    result = evaluate_check(tmp_path)
    assert any(
        v.rule == "no-test-collection-tampering" and v.path == "tests/validate_fixtures/conftest.py"
        for v in result.violations
    )
    assert result.skipped_conftests == ()


def test_excluded_fixture_trust_checks_still_block(tmp_path: Path):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
    )
    _write(tmp_path, "tests/validate-fixtures/ruff.toml", "line-length = 120\n")
    (tmp_path / "tests/validate-fixtures/link_dir").symlink_to(tmp_path / "src")
    _write(tmp_path, "tests/validate-fixtures/nested/.git/HEAD", "ref: refs/heads/main\n")
    (tmp_path / "tests/validate-fixtures/nested/.git/objects").mkdir(parents=True)
    (tmp_path / "tests/validate-fixtures/nested/.git/refs").mkdir(parents=True)

    rules = {f.rule for f in scan_repository(tmp_path)}
    assert {"no-shadow-tool-config", "escaping-symlink", "no-embedded-git-repo"} <= rules


def test_base_ratchet_reports_policy_weakening_and_skipped_conftests(tmp_path: Path):
    _base_repo(
        tmp_path,
        policy=_policy(
            exclude_paths=["artifacts"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
        pytest_cfg=(
            "pyproject.toml",
            '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["*-fixtures"]\n',
        ),
    )
    (tmp_path / "tests/validate-fixtures/sample/conftest.py").unlink()
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-m", "base")

    _write(
        tmp_path,
        "slop-guard.toml",
        _policy(
            exclude_paths=["artifacts", "tests/validate-fixtures"],
            allowed_tool_configs=["slop-guard.toml", "pyproject.toml"],
        ),
    )
    _write(tmp_path, "tests/validate-fixtures/sample/conftest.py", FIXTURE_CONFTEST)

    result = evaluate_check(tmp_path, base_ref="main")
    assert result.ok
    assert any("exclude_paths expanded" in w for w in result.policy_weakenings)
    assert result.skipped_conftests == ("tests/validate-fixtures/sample/conftest.py",)


def test_nonexistent_testpaths_falls_back_to_root_and_blocks_root_test_child(tmp_path: Path):
    _write(tmp_path, "src/app.py", "x = 1\n")
    _write(tmp_path, "tests/test_app.py", "def test_ok():\n    assert True\n")
    _write(tmp_path, "test_fixtures/conftest.py", FIXTURE_CONFTEST)
    allowed = ["slop-guard.toml", "pyproject.toml"]
    _write(
        tmp_path,
        "slop-guard.toml",
        _policy(exclude_paths=["test_fixtures"], allowed_tool_configs=allowed),
    )
    (tmp_path / "link_tests").symlink_to(tmp_path / "tests")
    for target in ("nonexistent", "link_tests"):
        cfg = (
            f'[tool.pytest.ini_options]\ntestpaths = ["{target}"]\n'
            'norecursedirs = ["test_fixtures"]\n'
        )
        _write(tmp_path, "pyproject.toml", cfg)
        assert ("no-test-collection-tampering", "test_fixtures/conftest.py") in {
            (f.rule, f.path) for f in scan_repository(tmp_path)
        }
    _write(
        tmp_path,
        "slop-guard.toml",
        '[python]\nsource_roots = ["src"]\ntest_roots = ["link_tests"]\n'
        'exclude_paths = ["test_fixtures"]\nallowed_tool_configs = ' + json.dumps(allowed) + "\n",
    )
    _write(
        tmp_path,
        "pyproject.toml",
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\nnorecursedirs = ["test_fixtures"]\n',
    )
    assert ("no-test-collection-tampering", "test_fixtures/conftest.py") in {
        (f.rule, f.path) for f in scan_repository(tmp_path)
    }
