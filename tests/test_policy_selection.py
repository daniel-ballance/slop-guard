"""The base supplies policy until the owner approves the current diff."""

import json
import subprocess
from pathlib import Path

import pytest

from slop_guard.cli import main


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def _commit(repo: Path) -> str:
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: snapshot")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.name", "Owner")
    _git(tmp_path, "config", "user.email", "owner@example.com")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("a=1\nb=2\n")
    _commit(tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "snapshot",
    [
        ("slop-guard.toml", "[python]\n", 'source_roots=["src"]'),
        ("waivers.toml", "", "# comment"),
        ("pyproject.toml", "[tool.slop-guard]\n", 'test_roots=["tests"]'),
    ],
)
@pytest.mark.parametrize("operation", ["add", "edit", "delete"])
def test_policy_diff_always_blocks(repo, snapshot, operation, capsys):
    name, content, change = snapshot
    path = repo / name
    if operation != "add":
        path.write_text(content)
        _commit(repo)
    if operation == "delete":
        path.unlink()
    else:
        path.write_text(content + change)
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["policy_source"] == "base"
    assert payload["policy_sha"] == payload["base_sha"]
    assert payload["config_changes_allowed"] == []
    (finding,) = payload["violations"]
    assert (finding["rule"], finding["path"], finding["blocking"]) == (
        "protected-config-modified",
        name,
        True,
    )
    if operation == "add":
        for part in (
            "base has no slop-guard policy",
            "first adoption",
            "owner",
            "review",
            "--allow-config-changes",
        ):
            assert part in finding["message"]


def test_approved_policy_applies_to_both_trees(repo: Path, capsys):
    policy = repo / "slop-guard.toml"
    policy.write_text('[python]\nmax_file_loc=1\nrequired_version="0.2.0"')
    args = ["check", str(repo), "--json"]
    assert main(args) == 1
    full = json.loads(capsys.readouterr().out)
    assert full["policy_source"] == "worktree"
    assert full["policy_sha"] is None
    assert full["config_changes_allowed"] == []
    assert [v["rule"] for v in full["violations"]] == ["max-file-loc"]
    args += ["--base", "HEAD", "--allow-config-changes"]
    assert main(args) == 0
    out = capsys.readouterr()
    payload = json.loads(out.out)
    assert payload["grandfathered_count"] == 1
    assert payload["policy_source"] == "head"
    assert payload["policy_sha"] is None
    assert payload["config_changes_allowed"] == [policy.name]
    assert policy.name in out.err
    assert "head policy" in out.err
    policy.write_text('[python]\nrequired_version="<0.2"')
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["rule"] == "engine-version-mismatch"


def test_no_protected_diff_keeps_base_policy(repo: Path, capsys):
    (repo / "pyproject.toml").write_text("[tool.ruff]\n")
    args = ["check", str(repo), "--base", "HEAD", "--json", "--allow-config-changes"]
    assert main(args) == 0
    out = capsys.readouterr()
    assert not out.err
    result = json.loads(out.out)
    assert result["policy_source"] == "base"
    assert result["policy_sha"] == result["base_sha"]
    assert result["config_changes_allowed"] == []
    assert main([*args, "--protect-configs"]) == 0
    out = capsys.readouterr()
    assert "pyproject.toml" in out.err
    assert "head policy" in out.err
    assert json.loads(out.out)["config_changes_allowed"] == ["pyproject.toml"]


def test_compares_policy_to_base_tip_even_on_divergence(repo: Path, capsys):
    _git(repo, "branch", "feature")
    (repo / "pyproject.toml").write_text("[tool.slop-guard]\nmax_file_loc = 1")
    tip = _commit(repo)
    _git(repo, "switch", "feature")
    assert main(["check", str(repo), "--base", "main", "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["base_sha"] != tip == result["policy_sha"]
    assert result["grandfathered_count"] == 1
    assert result["violations"][0]["path"] == "pyproject.toml"


@pytest.mark.parametrize("flag", ["--protect-configs", "--allow-config-changes"])
def test_config_flags_require_base(flag, capsys):
    assert main(["check", flag]) == 2
    assert "--base" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args", [["--policy-ref", "HEAD"], ["--policy-ref=HEAD"], ["--policy-ref"]]
)
def test_removed_flag(args, capsys):
    assert main(["check", *args]) == 2
    assert "policy is now read from --base" in capsys.readouterr().err


def test_ignored_policy_and_file_mode_are_protected(repo: Path, capsys):
    policy = repo / "slop-guard.toml"
    (repo / ".gitignore").write_text("slop-guard.toml\n")
    policy.write_text("[python]\n")
    args = ["check", str(repo), "--base", "HEAD", "--json"]
    assert main(args) == 1
    assert (
        json.loads(capsys.readouterr().out)["violations"][0]["rule"] == "protected-config-modified"
    )
    (repo / ".gitignore").unlink()
    _commit(repo)
    policy.chmod(0o755)
    assert main(args) == 1
    assert (
        json.loads(capsys.readouterr().out)["violations"][0]["rule"] == "protected-config-modified"
    )


def test_invalid_head_cannot_replace_or_break_the_base_scan(repo, capsys):
    policy = repo / "pyproject.toml"
    policy.write_text("[tool.slop-guard]\nmax_file_loc=1\n")
    _commit(repo)
    for change in ("[tool.slop-guard]\nmax_file_loc=true", "not toml"):
        policy.write_text(change)
        args = ["check", str(repo), "--base", "HEAD", "--json"]
        assert main(args) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["policy_source"] == "base"
        assert result["grandfathered_count"] == 1
        assert [v["path"] for v in result["violations"]] == [policy.name]
        assert main([*args, "--allow-config-changes"]) == 2
        capsys.readouterr()


def test_approval_reports_only_protected_changes_in_order(repo: Path, capsys):
    (repo / "src/app.py").write_text("a=2")
    (repo / "uv.lock").touch()
    (repo / "slop-guard.toml").write_text("[python]")
    (repo / "conftest.py").touch()
    args = ["check", str(repo), "--base", "HEAD", "--json", "--protect-configs"]
    assert main([*args, "--allow-config-changes"]) == 0
    out = capsys.readouterr()
    paths = ["conftest.py", "slop-guard.toml", "uv.lock"]
    assert json.loads(out.out)["config_changes_allowed"] == paths
    assert all(path in out.err for path in paths)
