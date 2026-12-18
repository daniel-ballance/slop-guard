"""Exercise policy discovery and trust boundaries in a mixed repository."""

import io
import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from slop_guard.approval import ApproveStreams, run_approve
from slop_guard.cli import main
from slop_guard.config import load_config
from slop_guard.doctor import run_doctor
from slop_guard.init import apply_init
from slop_guard.ratchet import evaluate_check
from slop_guard.scan import scan_repository

PROJECT = "scripts/pareto"
SRC = f"{PROJECT}/src"
SHIMS = f"{SRC}/pareto/_shims"
APP = f"{SRC}/pareto/app.py"
MANIFEST = f"{PROJECT}/pyproject.toml"
LOCK = f"{PROJECT}/uv.lock"
TOOLS = ".pi/skills/pareto/scripts"
POLICY = "slop-guard.toml"
TS = b'[ts]\r\nsource_roots = ["packages"]\r\n'
LOCK_TEXT = '[[package]]\nname = "real"\nversion = "2.1"\n'


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _write(repo: Path, name: str, text: str) -> Path:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _commit(repo: Path) -> None:
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: review policy")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "dev@example.com")
    _git(tmp_path, "config", "user.name", "Dev")
    for name, text in {
        "package.json": "{}",
        MANIFEST: '[project]\nname="pareto"\n[tool.ruff]\n[tool.ty]\n[tool.pytest]\n',
        LOCK: LOCK_TEXT,
        f"{PROJECT}/.python-version": "3.15\n",
        "scripts/check.sh": "true\n",
        APP: "x=1  # old\n",
        f"{TOOLS}/run.py": "x=2\n",
        f"{PROJECT}/tests/test_app.py": "assert True\n",
        "global/tests/test_policy.py": "assert True\n",
        ".github/CODEOWNERS": "* @owners\n",
    }.items():
        _write(tmp_path, name, text)
    _commit(tmp_path)
    return tmp_path


@pytest.fixture
def adopted(repo: Path) -> Path:
    apply_init(repo)
    with (repo / POLICY).open("a") as out:
        out.write(f'shim_paths=["{SHIMS}"]\nmax_shim_files=1\n')
    _commit(repo)
    return repo


def _diff(repo: Path, *, protect: bool = False):
    return evaluate_check(repo, base_ref="HEAD", protect_configs=protect)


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


def test_doctor_init_and_existing_ts_policy(repo: Path):
    report = run_doctor(repo)
    assert report.nested_projects == (PROJECT,)
    assert set(report.source_roots) == {SRC, TOOLS}
    assert set(report.test_roots) == {"global/tests", f"{PROJECT}/tests"}
    assert MANIFEST in report.warnings[0]
    actions = apply_init(repo, include_github=True, dry_run=True)
    assert [a.rel_path for a in actions] == [POLICY, ".github/workflows/slop-guard.yml"]
    assert not (repo / POLICY).exists()
    (repo / POLICY).write_bytes(TS)
    assert apply_init(repo, include_github=True)[0].kind == "append"
    assert (repo / POLICY).read_bytes().startswith(TS)
    assert not (repo / "pyproject.toml").exists()
    assert (repo / ".github/CODEOWNERS").read_text() == "* @owners\n"
    workflow = (repo / actions[1].rel_path).read_text()
    assert "github.event.pull_request.base.sha" in workflow
    assert 'python-version: "3.15"' in workflow
    assert re.search(r"uses: daniel-ballance/slop-guard@[a-f0-9]{40}\n", workflow)
    assert apply_init(repo, include_github=True) == []
    assert load_config(repo).source_roots == report.source_roots
    assert MANIFEST in load_config(repo).allowed_tool_configs
    _write(repo, POLICY, '[python]\ntest_roots=["gone"]\n')
    assert "Missing configured root: gone" in run_doctor(repo).warnings


def test_init_escapes_path_and_refuses_workflow_injection(repo: Path):
    _write(repo, 'a"b/scripts/extra.py', "")
    with pytest.raises(ValueError, match="numeric"):
        apply_init(repo, include_github=True, python_version='3.15"\n        run: bad')
    apply_init(repo)
    assert 'a"b/scripts' in tomllib.loads((repo / POLICY).read_text())["python"]["source_roots"]


def test_first_adoption_requires_owner_approval(repo: Path, capsys):
    apply_init(repo)
    args = ["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]
    assert main(args) == 1
    data = json.loads(capsys.readouterr().out)
    assert "first adoption" in data["violations"][0]["message"]
    assert data["policy_sha"] == data["base_sha"]
    assert {f["rule"] for f in data["violations"]} == {
        "protected-config-modified",
        "no-shadow-tool-config",
    }
    assert data["resolved_count"] == 0
    _approve(repo)
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["grandfathered_count"] == 1
    _commit(repo)
    assert main(args) == 0


def test_trusted_config_protects_gate_nested_files_and_lock(adopted: Path, capsys):
    paths = {MANIFEST, LOCK, "scripts/check.sh", f"{PROJECT}/.python-version"}
    for path in paths:
        with (adopted / path).open("a") as out:
            out.write("\n")
    result = _diff(adopted, protect=True)
    assert {v.path for v in result.violations if v.blocking} == paths
    _approve(adopted)
    assert main(["check", str(adopted), "--base", "HEAD", "--protect-configs"]) == 0
    capsys.readouterr()
    _write(adopted, f"{SRC}/pytest.toml", "[pytest]")
    _write(adopted, f"{SRC}/.pytest.toml", "[pytest]")
    assert len(_diff(adopted).violations) == 2


def test_head_cannot_weaken_trusted_policy_or_insert_manifest(adopted: Path):
    _write(
        adopted,
        POLICY,
        f"""[python]
source_roots=["{SRC}"]
disabled_rules=["no-hash-comments"]
exclude_paths=["{TOOLS}"]
allowed_tool_configs=["{SRC}/pyproject.toml"]
shim_paths=["{SRC}"]
max_file_loc=999
""",
    )
    _write(
        adopted,
        "waivers.toml",
        f"""[[waiver]]
rule="no-hash-comments"
path="{TOOLS}"
reason="self approved"
expires=2099-01-01
""",
    )
    _write(adopted, f"{SRC}/pyproject.toml", "[tool.ruff]\n")
    _write(adopted, f"{TOOLS}/run.py", "x = 1 # new\n" + "x=1\n" * 350)
    _write(adopted, APP, "x = object.__setattr__\n")
    assert {v.rule for v in _diff(adopted).violations} == {
        "no-shadow-tool-config",
        "no-hash-comments",
        "max-file-loc",
        "no-object-setattr-outside-shims",
        "protected-config-modified",
    }


def test_subproject_ratchet_uses_scoped_base_and_handles_rename(adopted: Path, monkeypatch, capsys):
    project = adopted / PROJECT
    _git(adopted, "mv", APP, f"{SRC}/pareto/new.py")
    for path in (str(project), "."):
        if path == ".":
            monkeypatch.chdir(project)
        assert main(["check", path, "--base", "HEAD", "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["grandfathered_count"] == 1


def test_missing_trusted_tests_and_empty_source_roots_block(adopted: Path):
    _git(adopted, "rm", "-r", "global/tests", f"{TOOLS}/run.py")
    _write(adopted, f"{TOOLS}/README.md", "moved")
    assert {v.rule for v in _diff(adopted).violations} == {"missing-test-tree", "empty-src-tree"}


@pytest.mark.parametrize("name", [POLICY, "pyproject.toml", "waivers.toml", ".github/workflows"])
def test_initializer_refuses_symlink_writes(repo: Path, name: str):
    external = _write(repo, "external", "[ts]\n")
    (repo / name).symlink_to(external)
    with pytest.raises(ValueError, match="symlink"):
        apply_init(repo, include_github=True)
    assert external.read_text() == "[ts]\n"
    assert not (repo / ".github/workflows/slop-guard.yml").exists()


def test_regular_nested_git_and_linked_lock_or_allowed_manifest_block(adopted: Path):
    _git(adopted, "init", "nested")
    for name in (MANIFEST, LOCK, f"{PROJECT}/.python-version"):
        (adopted / name).unlink()
        (adopted / name).symlink_to("missing")
    violations = _diff(adopted).violations
    assert {(v.rule, v.path) for v in violations if v.blocking} == {
        ("escaping-symlink", MANIFEST),
        ("escaping-symlink", LOCK),
        ("escaping-symlink", f"{PROJECT}/.python-version"),
        ("no-embedded-git-repo", "nested"),
    }


def test_base_workspace_glob_does_not_approve_head_only_manifest(repo: Path):
    _write(repo, "pyproject.toml", '[tool.uv.workspace]\nmembers=["scripts/*"]')
    _write(repo, "scripts/other/src/b.py", "x=1")
    _commit(repo)
    _write(repo, "scripts/other/pyproject.toml", "[tool.ruff]")
    assert [v.path for v in _diff(repo).violations] == ["scripts/other/pyproject.toml"]


def test_nested_retirement_uses_trusted_lock_location_and_current_version(adopted: Path):
    _write(adopted, f"{SHIMS}/demo.py", '"""SHIM(real): concrete gap\nRemove when: real >= 3"""')
    _write(adopted, "uv.lock", LOCK_TEXT.replace("2.1", "5"))
    _commit(adopted)
    assert _diff(adopted).ok
    _write(adopted, LOCK, LOCK_TEXT.replace("2.1", "3"))
    _write(adopted, f"{SRC}/uv.lock", LOCK_TEXT)
    assert [v.rule for v in _diff(adopted).violations] == ["shim-retirement-due"]
    (adopted / LOCK).unlink()
    assert [v.rule for v in _diff(adopted).violations] == ["shim-unknown-package"]


def test_no_lock_cannot_verify_threshold_or_trust_new_lock(adopted: Path):
    _git(adopted, "rm", LOCK)
    _commit(adopted)
    _write(adopted, f"{SHIMS}/demo.py", '"""SHIM(real): gap\nRemove when: real >= 3"""')
    _write(adopted, "uv.lock", LOCK_TEXT)
    assert [v.rule for v in _diff(adopted).violations] == ["shim-unknown-package"]


def test_shim_tag_reason_budget_and_init(adopted: Path):
    _write(adopted, f"{SHIMS}/one.py", '"""SHIM(real):\nRemove when: real >= 4"""')
    _write(adopted, f"{SHIMS}/two.pyi", '"""SHIM(fake): upstream issue\nRemove when: fake >= 3"""')
    _write(adopted, f"{SHIMS}/__init__.py", "__all__ = run_side_effect()")
    assert {f.rule for f in scan_repository(adopted)} == {
        "no-hash-comments",
        "shim-budget-exceeded",
        "shim-unknown-package",
        "shim-invalid-reason",
        "shim-init-exports-only",
    }


def test_force_added_ignored_cache_and_excluded_symlink_block(adopted: Path):
    hidden = f"{SRC}/.venv/app.py"
    _write(adopted, ".gitignore", ".venv/\n")
    _write(adopted, hidden, "x=1")
    _git(adopted, "add", "-f", hidden)
    (adopted / SRC / "venv").symlink_to(".venv", target_is_directory=True)
    assert {v.rule for v in _diff(adopted).violations} == {
        "tracked-gitignored-file",
        "escaping-symlink",
    }


def test_git_policy_must_be_regular(repo: Path, capsys):
    (repo / POLICY).symlink_to("elsewhere")
    _commit(repo)
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 2
    assert "regular file" in json.loads(capsys.readouterr().out)["error"]


def test_escaping_base_symlink_can_be_removed_but_never_grandfathered(adopted: Path):
    link = adopted / SRC / "link.py"
    link.symlink_to("/missing.py")
    _commit(adopted)
    assert [v.rule for v in _diff(adopted).violations] == ["escaping-symlink"]
    link.unlink()
    assert _diff(adopted).ok


def test_base_config_blocks_head_only_exemption(adopted: Path, capsys):
    _write(adopted, POLICY, '[python]\ndisabled_rules=["no-hash-comments"]\n')
    _write(adopted, APP, "x=1 # replacement\n")
    assert main(["check", str(adopted), "--base", "HEAD", "--json"]) == 1
    assert {v["rule"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        "protected-config-modified",
        "no-hash-comments",
    }


def test_implicit_tests_added_at_head_and_deleted_test_files_are_checked(repo: Path):
    _write(repo, "tests/test_added.py", 'import pytest\npytest.skip("hide")')
    _git(repo, "rm", "global/tests/test_policy.py")
    _write(repo, "global/tests/README.md", "No tests left.")
    assert {v.rule for v in _diff(repo).violations} == {
        "no-shadow-tool-config",
        "missing-test-tree",
        "no-unapproved-test-skip",
    }


def test_extra_retirement_conditions_cannot_hide_expiry(adopted: Path):
    _write(
        adopted,
        f"{SHIMS}/demo.py",
        '"""SHIM(real): known gap\nRemove when: real >= 4\nRemove when: review-by: 2000-01-01"""',
    )
    _commit(adopted)
    assert [v.rule for v in _diff(adopted).violations] == ["shim-retirement-due"]


def test_waived_legacy_debt_is_not_reported_as_resolved(adopted: Path):
    _write(
        adopted,
        "waivers.toml",
        f'[[waiver]]\nrule="no-hash-comments"\npath="{APP}"\nreason="defer"\nexpires=2099-01-01',
    )
    _commit(adopted)
    result = _diff(adopted)
    assert result.waived_count == 1
    assert result.resolved_count == 0
