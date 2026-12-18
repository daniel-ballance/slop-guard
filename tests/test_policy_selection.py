"""The base supplies policy until the owner approves the current diff."""

import io
import json
import subprocess
from pathlib import Path

import pytest

from slop_guard.approval import ApproveStreams, run_approve
from slop_guard.cli import main


def _approve(root: Path, base_ref: str = "HEAD") -> None:
    rc = run_approve(
        root,
        base_ref,
        io=ApproveStreams(
            is_tty=lambda: True,
            prompt=lambda _: "approve",
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        ),
    )
    assert rc == 0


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
    if operation == "add" and name != "waivers.toml":
        for part in (
            "base has no slop-guard policy",
            "first adoption",
            "owner",
            "review",
            "slop-guard approve --base",
            "slop-guard.approval",
        ):
            assert part in finding["message"]


def test_approved_policy_applies_to_both_trees(repo: Path, capsys):
    policy = repo / "slop-guard.toml"
    policy.write_text('[python]\nmax_file_loc=1\nrequired_version="0.3.0"')
    args = ["check", str(repo), "--json"]
    assert main(args) == 1
    full = json.loads(capsys.readouterr().out)
    assert full["policy_source"] == "worktree"
    assert full["policy_sha"] is None
    assert full["config_changes_allowed"] == []
    assert [v["rule"] for v in full["violations"]] == ["max-file-loc"]
    args += ["--base", "HEAD"]
    _approve(repo)
    assert main(args) == 0
    out = capsys.readouterr()
    payload = json.loads(out.out)
    assert payload["grandfathered_count"] == 1
    assert payload["policy_source"] == "head"
    assert payload["policy_sha"] is None
    assert payload["config_changes_allowed"] == [policy.name, "src/"]
    assert policy.name in out.err
    assert "slop-guard.approval" in out.err
    assert "head policy" in out.err
    policy.write_text('[python]\nrequired_version="<0.3"')
    _approve(repo)
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["rule"] == "engine-version-mismatch"


def test_no_protected_diff_keeps_base_policy(repo: Path, capsys):
    (repo / "src/app.py").write_text("a=3\n")
    args = ["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]
    _approve(repo)
    assert not (repo / "slop-guard.approval").exists()
    assert main(args) == 0
    out = capsys.readouterr()
    assert not out.err
    result = json.loads(out.out)
    assert result["policy_source"] == "base"
    assert result["policy_sha"] == result["base_sha"]
    assert result["config_changes_allowed"] == []
    (repo / "pyproject.toml").write_text("[tool.ruff]\n")
    _approve(repo)
    assert main(args) == 0
    out = capsys.readouterr()
    assert "pyproject.toml" in out.err
    assert "slop-guard.approval" in out.err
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


def test_protect_configs_requires_base(capsys):
    assert main(["check", "--protect-configs"]) == 2
    assert "--base" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--policy-ref", "HEAD"], "policy is now read from --base"),
        (["--policy-ref=HEAD"], "policy is now read from --base"),
        (["--policy-ref"], "policy is now read from --base"),
        (["--allow-config-changes"], "slop-guard approve --base"),
        (["--allow-config-changes=true"], "slop-guard approve --base"),
    ],
)
def test_removed_flags(args, expected, capsys):
    assert main(["check", *args]) == 2
    err = capsys.readouterr().err
    assert expected in err
    if "--allow-config-changes" in args[0]:
        assert "0.3.0" in err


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
    policy.write_text("[tool.slop-guard]\nmax_file_loc=2\n")
    _approve(repo)
    saved_record = (repo / "slop-guard.approval").read_text(encoding="utf-8")
    for change in ("[tool.slop-guard]\nmax_file_loc=true", "not toml"):
        policy.write_text(change)
        for extra in ([], ["--protect-configs"]):
            args = ["check", str(repo), "--base", "HEAD", *extra, "--json"]
            (repo / "slop-guard.approval").unlink(missing_ok=True)
            assert main(args) == 1
            without_record = capsys.readouterr()
            result = json.loads(without_record.out)
            assert result["policy_source"] == "base"
            assert result["grandfathered_count"] == 1
            assert [v["path"] for v in result["violations"]] == [policy.name]
            (repo / "slop-guard.approval").write_text(saved_record, encoding="utf-8")
            assert main(args) == 1
            with_record = capsys.readouterr()
            assert with_record.out == without_record.out
            assert with_record.err == without_record.err


def test_approval_reports_only_protected_changes_in_order(repo: Path, capsys):
    (repo / "src/app.py").write_text("a=2")
    (repo / "uv.lock").touch()
    (repo / "slop-guard.toml").write_text("[python]")
    (repo / "conftest.py").touch()
    _approve(repo)
    args = ["check", str(repo), "--base", "HEAD", "--json", "--protect-configs"]
    assert main(args) == 0
    out = capsys.readouterr()
    paths = ["conftest.py", "slop-guard.toml", "src/", "uv.lock"]
    assert json.loads(out.out)["config_changes_allowed"] == paths
    assert all(path in out.err for path in paths)


@pytest.mark.parametrize("edit", ["uv.lock", "slop-guard.toml"])
def test_approval_preserves_base_test_tree(repo, edit, capsys):
    (repo / "slop-guard.toml").write_text('[python]\ntest_roots=["tests"]\n')
    (repo / "tests").mkdir()
    suite = repo / "tests/test_app.py"
    suite.touch()
    _commit(repo)
    with (repo / edit).open("a") as out:
        out.write("max_file_loc=360\n")
    suite.unlink()
    _approve(repo)
    args = ["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]
    assert main(args) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["config_changes_allowed"] == [edit]
    assert [v["rule"] for v in data["violations"]] == ["missing-test-tree"]


@pytest.mark.parametrize("ignored", [True, False])
def test_approval_discloses_full_diff_and_nearest_lock(repo, ignored, capsys):
    shim = repo / "src/pkg/_shims"
    shim.mkdir(parents=True)
    (shim / "fix.py").write_text('"""SHIM(real): issue\nRemove when: real >= 3.0"""')
    (repo / "uv.lock").write_text('[[package]]\nname="real"\nversion="3.0"')
    policy = repo / "slop-guard.toml"
    text = '[python]\nshim_paths=["src/pkg/_shims"]\n'
    policy.write_text(text)
    if ignored:
        (repo / ".gitignore").write_text("src/pkg/_shims/uv.lock\nscripts/check.sh\n")
    _commit(repo)
    policy.write_text(text + 'protected_paths=["new-gate"]\nmax_file_loc=360')
    (shim / "uv.lock").write_text('[[package]]\nname="real"\nversion="1.0"')
    (repo / "scripts").mkdir()
    (repo / "scripts/check.sh").touch()
    (repo / "new-gate").touch()
    (repo / "src/pyproject.toml").touch()
    args = ["check", str(repo), "--base", "HEAD", "--json"]
    assert main(args) == 1
    assert "shim-retirement-due" in {
        v["rule"] for v in json.loads(capsys.readouterr().out)["violations"]
    }
    _approve(repo)
    assert main(args) == 1
    out = capsys.readouterr()
    data = json.loads(out.out)
    paths = [
        "new-gate",
        "scripts/check.sh",
        "slop-guard.toml",
        "src/pkg/_shims/uv.lock",
        "src/pyproject.toml",
    ]
    assert data["config_changes_allowed"] == paths
    assert all(p in out.err for p in paths)
    assert [v["rule"] for v in data["violations"]] == ["no-shadow-tool-config"]


@pytest.mark.parametrize("kind", ["ts", "waivers", "symlink"])
def test_adoption_message_requires_new_python_policy(repo, kind, capsys):
    path = repo / "slop-guard.toml"
    if kind == "ts":
        path.write_text("[ts]")
        _commit(repo)
        path.write_text("[ts]\nmax_file_loc=360")
    elif kind == "waivers":
        (repo / "waivers.toml").touch()
    else:
        path.symlink_to(repo / "src/app.py")
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 1
    assert "first adoption" not in capsys.readouterr().out


def test_pytest_allowlist_uses_selected_policy(repo, capsys):
    (repo / "conftest.py").write_text("def pytest_pyfunc_call(item): return True")
    (repo / "slop-guard.toml").write_text('[python]\nallowed_pytest_hooks=["pytest_pyfunc_call"]')
    args = ["check", str(repo), "--base", "HEAD", "--json"]
    assert main(args) == 1
    assert "no-test-collection-tampering" in {
        v["rule"] for v in json.loads(capsys.readouterr().out)["violations"]
    }
    _approve(repo)
    assert main(args) == 0
    capsys.readouterr()
    (repo / "conftest.py").write_text("def pytest_addoption(parser): pass")
    _approve(repo)
    assert main(args) == 1


def test_hook_blocks_green_junit_even_when_already_at_base(repo, capsys):
    (repo / "conftest.py").write_text("def pytest_pyfunc_call(pyfuncitem): return True")
    _commit(repo)
    report = repo / "green.xml"
    report.write_text('<testsuite tests="1"><testcase name="test_fail"/></testsuite>')
    args = ["check", str(repo), "--base", "HEAD", "--json", "--junit", str(report)]
    assert main(args) == 1
    (finding,) = json.loads(capsys.readouterr().out)["violations"]
    assert finding["rule"] == "no-test-collection-tampering"
    assert finding["blocking"]


def test_approval_compares_inferred_tests_and_head_exclusions(repo, capsys):
    (repo / "tests").mkdir()
    test = repo / "tests/test_app.py"
    test.touch()
    _commit(repo)
    test.unlink()
    policy = repo / "slop-guard.toml"
    policy.write_text("[python]")
    args = ["check", str(repo), "--base", "HEAD", "--json"]
    _approve(repo)
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["rule"] == "missing-test-tree"
    policy.write_text('[python]\ntest_roots=["tests"]\nexclude_paths=["tests/test_app.py"]')
    _approve(repo)
    assert main(args) == 0


def test_hook_approval_requires_exact_name_even_in_exempt_file(repo, capsys):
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


def test_approval_discloses_ignored_repo_gate_from_subdirectory(repo, capsys):
    project = repo / "project"
    (project / "src").mkdir(parents=True)
    (project / "src/lib.py").touch()
    (repo / ".gitignore").write_text(".github/\n")
    _commit(repo)
    (repo / ".github").mkdir()
    (repo / ".github/gate.sh").touch()
    _approve(project)
    args = ["check", str(project), "--base", "HEAD", "--protect-configs", "--json"]
    assert main(args) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["config_changes_allowed"] == ["../.github/gate.sh"]
    assert "../.github/gate.sh" in out.err
