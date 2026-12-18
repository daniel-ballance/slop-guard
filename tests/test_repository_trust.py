"""Trust checks stay effective across paths, layouts and Git metadata."""

import json
import subprocess
from pathlib import Path

import pytest

from slop_guard.cli import main
from slop_guard.config import load_config, parse_config_text
from slop_guard.git import export_git_tree
from slop_guard.init import apply_init
from slop_guard.scan import scan_repository


def _git(repo: Path, *args: str):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _write(repo: Path, rel: str, text: str = "") -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _commit(repo: Path):
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: snapshot")


@pytest.fixture
def repo(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Owner")
    _git(root, "config", "user.email", "owner@example.com")
    _write(root, "src/app.py", "x=1")
    _commit(root)
    return root


def test_additional_configs_block_and_are_protected(repo, capsys):
    paths = {
        f"src/{name}"
        for name in (
            ".ignore",
            ".rgignore",
            ".markdownlint.json",
            ".markdownlint.jsonc",
            ".markdownlint.yaml",
            ".markdownlint.yml",
            ".markdownlintrc",
            ".flake8",
            ".pre-commit-config.yml",
            "pyrightconfig.json",
        )
    }
    for path in paths:
        _write(repo, path, "*")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)["violations"]
    for rule in ("no-shadow-tool-config", "protected-config-modified"):
        assert {v["path"] for v in findings if v["rule"] == rule and v["blocking"]} == paths


def test_trust_checks_ignore_structural_exclusions(repo):
    _git(repo, "init", "build/evil")
    _git(repo, "init", "src/.venv")
    _write(repo, "build/ruff.toml")
    _write(repo, "artifacts/pytest.ini")
    _write(repo.parent, "other/.ignore")
    (repo / "docs").symlink_to(repo.parent / "other", target_is_directory=True)
    assert {(v.rule, v.path) for v in scan_repository(repo) if v.blocking} == {
        ("no-embedded-git-repo", "build/evil"),
        ("no-embedded-git-repo", "src/.venv"),
        ("no-shadow-tool-config", "build/ruff.toml"),
        ("no-shadow-tool-config", "artifacts/pytest.ini"),
        ("escaping-symlink", "docs"),
    }


def test_only_git_ignored_untracked_caches_skipped(repo):
    _write(repo, ".gitignore", ".venv/\nnode_modules/\nbuild/\n")
    for name in ("node_modules", ".venv", "build"):
        _write(repo, f"{name}/ruff.toml")
    assert [v.path for v in scan_repository(repo)] == ["build/ruff.toml"]
    _git(repo, "add", "-f", "node_modules/ruff.toml")
    assert {v.rule for v in scan_repository(repo) if v.path == "node_modules/ruff.toml"} == {
        "no-shadow-tool-config",
        "tracked-gitignored-file",
    }


def test_python_only_layout_matches_git(repo):
    (repo / "src/app.py").unlink()
    for name in (
        "src/index.ts",
        "web/tests/foo.ts",
        "scripts/check.py",
        "myapp/__init__.py",
        "pkg/tests/test_app.py",
        "build/a/pyproject.toml",
        "build/a/src/app.py",
    ):
        _write(repo, name)
    _write(repo, "pyproject.toml", '[tool.uv.workspace]\nmembers=["build/*"]')
    (repo / "empty/tests").mkdir(parents=True)
    _commit(repo)
    for config in (load_config(repo), load_config(repo, base_ref="HEAD")):
        assert config.source_roots == ("myapp",)
        assert config.test_roots == ("pkg/tests",)
        assert "build/a/pyproject.toml" not in config.allowed_tool_configs


def test_discovery_avoids_root_scripts_and_empty_or_non_python_projects(repo):
    for name in (
        "scripts/check.py",
        "lib/pyproject.toml",
        "lib/src/js.ts",
        "tools/src/x.pyi",
        "tools/pyproject.toml",
        "empty/pyproject.toml",
    ):
        _write(repo, name)
    (repo / "empty/src").mkdir()
    assert load_config(repo).source_roots == ("src", "tools/src")


def test_excluded_fixtures_do_not_create_required_test_tree(repo):
    _write(repo, "tests/fixtures/example.py")
    _write(
        repo, "slop-guard.toml", '[python]\ntest_roots=["tests"]\nexclude_paths=["tests/fixtures"]'
    )
    _commit(repo)
    assert main(["check", str(repo), "--base", "HEAD"]) == 0


@pytest.mark.parametrize("value", ["\\", "\\\\", ".", "././", "/abs", "C:\\abs", "../pkg"])
def test_reject_degenerate_paths(value):
    path = json.dumps(value)
    with pytest.raises(ValueError, match="relative"):
        parse_config_text(None, slop_guard_toml_text=f"[python]\nsource_roots=[{path}]")
    with pytest.raises(ValueError, match="relative"):
        parse_config_text(
            None,
            waivers_text=(f'[[waiver]]\nrule="x"\npath={path}\nreason="ok"\nexpires=2099-01-01'),
        )


@pytest.mark.parametrize(
    "path", ["././pkg/pyproject.toml", "pkg//pyproject.toml", "pkg/./pyproject.toml"]
)
def test_normalize_paths_once(repo, path):
    _write(repo, "pkg/pyproject.toml")
    _write(repo, "slop-guard.toml", f'[python]\nallowed_tool_configs=["slop-guard.toml","{path}"]')
    assert scan_repository(repo) == []


def test_symlinks_above_checkout_are_allowed(repo):
    alias = repo.parent / "home"
    alias.symlink_to(repo.parent, target_is_directory=True)
    assert main(["check", str(alias / "repo")]) == 0
    assert main(["doctor", str(alias / "repo/src")]) == 0


def test_relative_target_checks_logical_cwd(repo, monkeypatch):
    alias = repo / "link"
    alias.symlink_to(repo / "src", target_is_directory=True)
    monkeypatch.chdir(alias)
    monkeypatch.setenv("PWD", str(alias))
    assert main(["doctor", "."]) == 2
    assert main(["doctor", str(alias)]) == 2


def test_base_export_ignores_attributes(repo, tmp_path, capsys):
    _write(repo, "tests/test_x.py", "import pytest\npytest.skip()")
    text = 'rev = "$Format:%H$" # debt'
    _write(repo, "src/app.py", text)
    _write(repo, ".gitattributes", "tests export-ignore\nsrc/app.py export-subst\n")
    (repo / "link").symlink_to(repo / "src/app.py")
    _commit(repo)
    dest = tmp_path / "export"
    dest.mkdir()
    export_git_tree(repo, "HEAD", dest)
    assert (dest / "src/app.py").read_text() == text
    assert (dest / "tests/test_x.py").is_file()
    assert not (dest / "link").is_symlink()
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["grandfathered_count"] == 2


def test_initializer_approves_only_present_configs_and_pins_release(repo):
    _write(repo, "tach.toml")
    apply_init(repo, include_github=True)
    assert set(load_config(repo).allowed_tool_configs) == {
        "tach.toml",
        "slop-guard.toml",
        "waivers.toml",
    }
    owners = (repo / ".github/CODEOWNERS").read_text()
    for name in ("_shims/", "scripts/check.py"):
        assert name in owners
    workflow = (repo / ".github/workflows/slop-guard.yml").read_text()
    assert "daniel-ballance/slop-guard@abc26aaa577d0a17653c937bc291f396dab2623f" in workflow
    assert "policy-ref" not in workflow


def test_initializer_rejects_old_interpreter(repo):
    assert main(["init", str(repo), "--github", "--python-version", "3.8"]) == 2
    assert not (repo / "slop-guard.toml").exists()
