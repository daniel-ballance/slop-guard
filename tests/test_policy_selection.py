"""Working-tree policy evaluation, removed flags, and pytest allowlist checks."""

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


def test_working_tree_policy_applies_immediately_to_both_scans(repo: Path, capsys):
    policy = repo / "slop-guard.toml"
    policy.write_text('[python]\nmax_file_loc=1\nrequired_version="0.3.0"')
    args = ["check", str(repo), "--json"]
    assert main(args) == 1
    full = json.loads(capsys.readouterr().out)
    assert full["policy_source"] == "worktree"
    assert full["policy_sha"] is None
    assert full["policy_weakenings"] == []
    assert [v["rule"] for v in full["violations"]] == ["max-file-loc"]

    args += ["--base", "HEAD"]
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["grandfathered_count"] == 1
    assert payload["policy_source"] == "worktree"
    assert payload["policy_weakenings"] == []

    policy.write_text('[python]\nrequired_version="<0.3"')
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["rule"] == "engine-version-mismatch"


def test_everyday_dev_file_edits_never_block_or_emit_notices(repo: Path, capsys):
    (repo / "pyproject.toml").write_text('[project]\nname="demo"\ndependencies=["pydantic"]\n')
    (repo / "uv.lock").write_text('[[package]]\nname="pydantic"\nversion="2.0.0"\n')
    (repo / "conftest.py").write_text("def fixture_helper():\n    return 1\n")
    (repo / ".gitignore").write_text("dist/\n")
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["violations"] == []
    assert payload["policy_weakenings"] == []


def test_invalid_head_policy_fails_with_clear_error(repo: Path, capsys):
    policy = repo / "pyproject.toml"
    policy.write_text("[tool.slop-guard]\nmax_file_loc=1\n")
    _commit(repo)
    for change in ("[tool.slop-guard]\nmax_file_loc=true", "not toml"):
        policy.write_text(change)
        assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 2
        assert json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--policy-ref", "HEAD"], "--policy-ref was removed"),
        (["--policy-ref=HEAD"], "--policy-ref was removed"),
        (["--policy-ref"], "--policy-ref was removed"),
        (["--allow-config-changes"], "--allow-config-changes was removed"),
        (["--allow-config-changes=true"], "--allow-config-changes was removed"),
        (["--protect-configs"], "--protect-configs was removed"),
    ],
)
def test_removed_flags(args, expected, capsys):
    assert main(["check", *args]) == 2
    assert expected in capsys.readouterr().err


def test_pytest_allowlist_applies_from_working_tree_policy(repo: Path, capsys):
    (repo / "slop-guard.toml").write_text('[python]\nsource_roots=["src"]\n')
    _commit(repo)
    (repo / "conftest.py").write_text("def pytest_pyfunc_call(item): return True")
    args = ["check", str(repo), "--base", "HEAD", "--json"]
    assert main(args) == 1
    assert "no-test-collection-tampering" in {
        v["rule"] for v in json.loads(capsys.readouterr().out)["violations"]
    }
    (repo / "slop-guard.toml").write_text('[python]\nallowed_pytest_hooks=["pytest_pyfunc_call"]')
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert any("allowed_pytest_hooks expanded" in w for w in payload["policy_weakenings"])


def test_hook_blocks_green_junit_even_when_already_at_base(repo: Path, capsys):
    (repo / "conftest.py").write_text("def pytest_pyfunc_call(pyfuncitem): return True")
    _commit(repo)
    report = repo / "green.xml"
    report.write_text('<testsuite tests="1"><testcase name="test_fail"/></testsuite>')
    args = ["check", str(repo), "--base", "HEAD", "--json", "--junit", str(report)]
    assert main(args) == 1
    (finding,) = json.loads(capsys.readouterr().out)["violations"]
    assert finding["rule"] == "no-test-collection-tampering"
    assert finding["blocking"]


def test_hook_allowlist_requires_exact_name_even_in_exempt_file(repo: Path, capsys):
    (repo / "conftest.py").write_text("def pytest_pyfunc_call(item): return True")
    (repo / "slop-guard.toml").write_text(
        '[python]\nguardrails_test_exempt_paths=["conftest.py"]\n'
        'allowed_pytest_hooks=["pytest_pyfunc_call/"]'
    )
    assert main(["check", str(repo), "--json"]) == 2
    assert "pytest_pyfunc_call/" in json.loads(capsys.readouterr().out)["error"]
    (repo / "slop-guard.toml").write_text('[python]\nguardrails_test_exempt_paths=["conftest.py"]')
    assert main(["check", str(repo), "--json"]) == 1
    (finding,) = json.loads(capsys.readouterr().out)["violations"]
    assert finding["rule"] == "no-test-collection-tampering"
