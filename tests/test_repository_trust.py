"""Trust checks stay effective across paths, layouts and Git metadata."""

import io
import json
import subprocess
from pathlib import Path

import pytest

from slop_guard.approval import ApproveStreams, run_approve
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


def _approve(repo: Path, base_ref: str = "HEAD") -> None:
    rc = run_approve(
        repo,
        base_ref,
        io=ApproveStreams(
            is_tty=lambda: True,
            prompt=lambda _: "approve",
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        ),
    )
    assert rc == 0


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
            "prek.toml",
            ".prek.toml",
            ".markdownlint-cli2.jsonc",
            ".markdownlint-cli2.yaml",
            ".markdownlint-cli2.cjs",
            ".markdownlintignore",
            ".rumdlignore",
            ".bandit",
            ".pylintrc",
            ".isort.cfg",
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
    _write(repo, "src/.venv/tracked.py")
    _git(repo, "add", "-f", "src/.venv/tracked.py")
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
    assert scan_repository(repo) == []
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
    for name in ("_shims/", "scripts/check.py", "/slop-guard.approval @maintainers"):
        assert name in owners
    workflow = (repo / ".github/workflows/slop-guard.yml").read_text()
    assert "daniel-ballance/slop-guard@4a0660983b4987a537a64f4a4d12160fcb648abf" in workflow
    assert "policy-ref" not in workflow
    assert "allow-config-changes" not in workflow
    assert "!github.event.created && github.event.before" in workflow
    assert "protect-configs:" in workflow


def test_initializer_rejects_old_interpreter(repo):
    assert main(["init", str(repo), "--github", "--python-version", "3.8"]) == 2
    assert not (repo / "slop-guard.toml").exists()


@pytest.mark.parametrize("link", [True, False])
def test_bare_repo_without_config(repo, link):
    folder = repo / "build/bare"
    _write(folder, "HEAD", "ref: refs/heads/main\n")
    (folder / "objects").mkdir()
    if link:
        (folder / "refs").symlink_to(repo / "src")
    else:
        (folder / "refs").mkdir()
    assert "no-embedded-git-repo" in {f.rule for f in scan_repository(repo)}


def test_custom_protected_links(repo):
    _write(repo, "slop-guard.toml", '[python]\nallowed_tool_configs=["extra", "slop-guard.toml"]')
    for name in ("scripts/check.sh", ".github/action", "extra"):
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).symlink_to(repo / "src/app.py")
    assert {f.path for f in scan_repository(repo) if f.rule == "escaping-symlink"} == {
        "scripts/check.sh",
        ".github/action",
        "extra",
    }


def test_gitignore_protected_but_not_shadow(repo, capsys):
    _write(repo, "src/.gitignore", "tmp/")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    (item,) = json.loads(capsys.readouterr().out)["violations"]
    assert (item["rule"], item["path"]) == ("protected-config-modified", "src/.gitignore")


def test_ignore_rules_require_approval(repo, capsys):
    _write(repo, ".gitignore", "old/\n")
    _commit(repo)
    _write(repo, ".gitignore", "new/\n")
    for name in ("old", "new"):
        _write(repo, f"{name}/ruff.toml")
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert [v["path"] for v in data["violations"]] == ["new/ruff.toml"]
    _approve(repo)
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert [v["path"] for v in data["violations"]] == ["old/ruff.toml"]


def test_git_ignored_directories_use_literal_names(repo):
    names = (".tox", ".nox", "mutants", "my-cache", ":cache", "nested/dir", "café")
    _write(repo, ".gitignore", "".join(f"{n}/\n" for n in names))
    for name in names:
        _write(repo, f"{name}/pyproject.toml")
    assert scan_repository(repo) == []
    _write(repo, "src*/pyproject.toml")
    _write(repo, ".gitignore", (repo / ".gitignore").read_text() + "src\\*/\n")
    assert scan_repository(repo) == []
    _git(repo, "--literal-pathspecs", "add", "-f", "my-cache/pyproject.toml", "src*/pyproject.toml")
    assert {(v.rule, v.path) for v in scan_repository(repo)} == {
        (rule, f"{directory}/pyproject.toml")
        for directory in ("my-cache", "src*")
        for rule in ("tracked-gitignored-file", "no-shadow-tool-config")
    }


def test_non_git_cache_fallback(tmp_path):
    _write(tmp_path, "src/app.py")
    for name in (
        ".venv",
        "venv",
        ".tox",
        ".nox",
        "mutants",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "build",
    ):
        _write(tmp_path, f"{name}/pyproject.toml")
    assert [v.path for v in scan_repository(tmp_path)] == ["build/pyproject.toml"]


def test_symlink_before_parent_traversal(repo, monkeypatch, capsys):
    external = repo.parent / "external"
    (external / "sub").mkdir(parents=True)
    _git(external, "init")
    (repo / "escape").symlink_to(external / "sub")
    monkeypatch.chdir(repo)
    for target in ("escape/..", str(repo / "escape/..")):
        assert main(["doctor", target, "--json"]) == 2
        assert "symlink" in json.loads(capsys.readouterr().out)["error"]


def test_alias_above_plain_target(tmp_path):
    _write(tmp_path, "real/project/src/app.py")
    (tmp_path / "alias").symlink_to(tmp_path / "real")
    assert main(["check", str(tmp_path / "alias/project")]) == 0
    assert main(["doctor", str(tmp_path / "alias")]) == 2


def test_workspace_root_member(repo):
    _write(repo, "pyproject.toml", '[tool.uv.workspace]\nmembers=[".", "./", "packages/*"]')
    _commit(repo)
    for config in (load_config(repo), load_config(repo, base_ref="HEAD")):
        assert config.source_roots == ("src",)


def test_flat_workspace_tests_not_source(repo):
    _write(repo, "pyproject.toml", '[tool.uv.workspace]\nmembers=["packages/*"]')
    _write(repo, "packages/a/pyproject.toml")
    _write(repo, "packages/a/a/__init__.py")
    _write(repo, "packages/a/tests/test_a.py", "# honest comment\npytest.skip()")
    assert [v.rule for v in scan_repository(repo)] == ["no-unapproved-test-skip"]


def test_nested_scripts_already_covered(repo):
    _write(repo, "src/pkg/scripts/tool.py")
    assert load_config(repo).source_roots == ("src",)


def test_source_and_tests_respect_encoding_cookie(repo):
    for name in ("src/lib.py", "tests/test_app.py"):
        _write(repo, name).write_bytes(b"# coding: latin-1\ns = 'caf\xe9'\n")
    assert [f.rule for f in scan_repository(repo)] == ["no-hash-comments"]


@pytest.mark.parametrize("path", ["CODEOWNERS", "docs/CODEOWNERS"])
def test_init_preserves_existing_owners(repo, path, capsys):
    owners = _write(repo, path, "* @owners")
    assert main(["init", str(repo), "--github"]) == 0
    assert not (repo / ".github/CODEOWNERS").exists()
    assert owners.read_text() == "* @owners"
    out = capsys.readouterr().out
    assert path in out
    assert "/slop-guard.toml @maintainers" in out


def test_target_cannot_loop_back_into_repo(repo):
    (repo / "escape").symlink_to(repo.parent)
    assert main(["doctor", str(repo / "escape/repo")]) == 2


def test_untrusted_ignore_cannot_hide_tracked_nested_config(repo, capsys):
    _write(repo, ".gitignore", "generated/\n")
    _commit(repo)
    _write(repo, "generated/deep/ruff.toml")
    _git(repo, "add", "-f", "generated/deep/ruff.toml")
    (repo / ".gitignore").unlink()
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 1
    assert "no-shadow-tool-config" in {
        v["rule"] for v in json.loads(capsys.readouterr().out)["violations"]
    }


def test_invalid_encoding_is_blocking(repo):
    for name in ("src/app.py", "tests/test_app.py"):
        _write(repo, name, "# coding: not-an-encoding\n")
    assert [f.rule for f in scan_repository(repo) if f.blocking] == ["syntax-error", "syntax-error"]


@pytest.mark.parametrize("source", ["local", "global"])
@pytest.mark.parametrize("base", [False, True])
def test_personal_excludes_never_trusted(repo, monkeypatch, source, base, capsys):
    _write(repo, ".vscode/settings.json", "{}")
    _commit(repo)
    home = repo.parent / "home"
    monkeypatch.setenv("HOME", str(home))
    patterns = "evil/\n.vscode/\n"
    if source == "local":
        _write(repo, ".git/info/exclude", patterns)
    else:
        excludes = _write(home, "ignore", patterns)
        _write(home, ".gitconfig", f"[core]\n excludesFile = {excludes}")
    _write(repo, "evil/ruff.toml")
    _write(repo, "evil/conftest.py", "def pytest_pyfunc_call(item): return True")
    args = ["--base", "HEAD", "--protect-configs"] if base else []
    assert main(["check", str(repo), "--json", *args]) == 1
    findings = json.loads(capsys.readouterr().out)["violations"]
    assert {v["rule"] for v in findings} == {
        "no-test-collection-tampering",
        "no-shadow-tool-config",
    } | ({"protected-config-modified"} if base else set())
    if base:
        assert {v["path"] for v in findings if v["rule"] == "protected-config-modified"} == {
            "evil/ruff.toml",
            "evil/conftest.py",
        }


@pytest.mark.parametrize(
    "folder", [".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache", "htmlcov", "nested/custom"]
)
def test_self_ignoring_tool_cache(repo, folder, capsys):
    _write(repo, f"{folder}/.gitignore", "# cache\n*\n")
    _write(repo, f"{folder}/ruff.toml")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["policy_source"] == "base"
    assert data["config_changes_allowed"] == []
    _approve(repo)
    assert not (repo / "slop-guard.approval").exists()


def test_cache_with_tracked_descendant_is_walked(repo, capsys):
    _write(repo, ".venv/sub/x.py")
    _commit(repo)
    _write(repo, ".venv/.gitignore", "*")
    _write(repo, ".venv/sub/ruff.toml")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    items = json.loads(capsys.readouterr().out)["violations"]
    assert {v["path"] for v in items if v["rule"] == "protected-config-modified"} == {
        ".venv/.gitignore",
        ".venv/sub/ruff.toml",
    }
    assert any(v["rule"] == "no-shadow-tool-config" for v in items)


def test_gitignore_becomes_directory(repo, capsys):
    path = _write(repo, ".gitignore", "build/\n")
    _commit(repo)
    path.unlink()
    _write(repo, ".gitignore/nested/ruff.toml")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        ".gitignore",
        ".gitignore/nested/ruff.toml",
    }


def test_flat_member_conftest_and_tests_only(repo):
    _write(repo, "pyproject.toml", '[tool.uv.workspace]\nmembers=["packages/*"]')
    for member in ("a", "b"):
        _write(repo, f"packages/{member}/pyproject.toml")
        _write(repo, f"packages/{member}/tests/test_a.py", "assert True")
    _write(repo, "packages/a/pkg/__init__.py")
    _write(repo, "packages/a/conftest.py", "# test\nimport pytest\npytest.skip()")
    assert [(v.rule, v.path) for v in scan_repository(repo)] == [
        ("no-unapproved-test-skip", "packages/a/conftest.py")
    ]


def test_resolve_cross_test_imports(repo):
    _write(repo, "tests/test_sibling.py")
    _write(
        repo,
        "tests/test_x.py",
        """import aiohttp.test_utils
from other import test_fn
from . import test_missing
from . import test_sibling
import tests.test_sibling
from tests.test_sibling import helper
import test_sibling
""",
    )
    assert [v.line for v in scan_repository(repo) if v.rule == "no-cross-test-import"] == [
        4,
        5,
        6,
        7,
    ]


def test_approved_inference_preserves_and_discloses(repo, capsys):
    (repo / "src/app.py").unlink()
    _write(repo, "pkg_a/__init__.py", "def f() -> int: return 1")
    _write(repo, "slop-guard.toml", "[python]\nmax_file_loc = 350")
    _write(repo, "uv.lock")
    _commit(repo)
    _write(repo, "uv.lock", "version=1")
    _write(repo, "src/x.py", "X=1")
    _write(
        repo,
        "pkg_a/__init__.py",
        "from typing import Any\n# bypass!\ndef f(x: Any) -> Any: return x",
    )
    _approve(repo)
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    out = capsys.readouterr()
    data = json.loads(out.out)
    assert data["config_changes_allowed"] == ["src/", "uv.lock"]
    assert data["inferred_roots_added"] == ["src"]
    assert "src" in out.err
    assert {v["path"] for v in data["violations"]} == {"pkg_a/__init__.py"}


def test_index_query_stops_at_symlinked_directory(repo):
    _write(repo, "slop-guard.toml", '[python]\nsource_roots=["src"]')
    (repo / "src").rename(repo / "real")
    (repo / "src").symlink_to("real", target_is_directory=True)
    assert {v.rule for v in scan_repository(repo)} == {"escaping-symlink"}


def test_cross_test_import_in_subdirectory(repo):
    _write(repo, "tests/feature/test_x.py", "import test_sibling")
    _write(repo, "tests/feature/test_sibling.py")
    assert [v.rule for v in scan_repository(repo)] == ["no-cross-test-import"]
