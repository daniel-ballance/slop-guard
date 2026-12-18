"""Regression tests for round-2 amendments A14, A15, A18, A20, and A23."""

import io
import json
import os
import shlex
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

from slop_guard.approval import (
    ApproveStreams,
    collect_protected_diff,
    git_entry_at_commit,
    git_worktree_entry,
    run_approve,
)
from slop_guard.cli import main


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def _commit(repo: Path, message: str = "test: snapshot") -> str:
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _approve(root: Path, base_ref: str = "main", reply: str = "approve") -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    rc = run_approve(
        root,
        base_ref,
        io=ApproveStreams(
            is_tty=lambda: True,
            prompt=lambda _: reply,
            stdout=stdout,
            stderr=stderr,
        ),
    )
    return rc, stdout.getvalue(), stderr.getvalue()


def _make_repo(tmp_path: Path, name: str = "repo", *, project: str = ".") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Owner")
    _git(repo, "config", "user.email", "owner@example.com")
    target = repo if project == "." else repo / project
    (target / "src").mkdir(parents=True)
    (target / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (target / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\n', encoding="utf-8")
    return repo


def _make_tool_repo(tmp_path: Path, name: str = "tool") -> tuple[Path, list[str]]:
    tool = tmp_path / name
    tool.mkdir()
    _git(tool, "init", "-b", "main")
    _git(tool, "config", "user.name", "Owner")
    _git(tool, "config", "user.email", "owner@example.com")
    commits: list[str] = []
    for label in ("v1", "v2"):
        (tool / "f").write_text(f"{label}\n", encoding="utf-8")
        commits.append(_commit(tool, f"rev {label}"))
    return tool, commits


def test_a20_submodule_ignore_all_cannot_hide_revision_change(tmp_path: Path, capsys):
    tool, (rev_a, rev_b) = _make_tool_repo(tmp_path)
    repo = _make_repo(tmp_path)
    _git(
        repo,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        str(tool),
        ".github/tool",
    )
    _git(repo / ".github/tool", "checkout", "-q", rev_a)
    _git(repo, "add", ".github/tool")
    _git(repo, "config", "-f", ".gitmodules", "submodule..github/tool.ignore", "all")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")
    _git(repo, "submodule", "deinit", "-f", ".github/tool")

    (repo / ".github/a").write_text("new\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    _commit(repo)

    _git(repo, "update-index", "--cacheinfo", f"160000,{rev_b},.github/tool")
    _git(repo, "commit", "-m", "bump submodule")

    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 1
    wide = json.loads(capsys.readouterr().out)
    assert {v["path"] for v in wide["violations"]} == {
        ".github/a",
        ".github/tool",
        "slop-guard.approval",
    }

    assert main(["check", str(repo), "--base", "main", "--json"]) == 0
    narrow = json.loads(capsys.readouterr().out)
    assert narrow["policy_source"] == "base"

    rc_re, out_re, _ = _approve(repo, "main")
    assert rc_re == 0
    review_line = next(line for line in out_re.splitlines() if line.startswith("Review with: "))
    assert "--ignore-submodules=none" in review_line
    diff_out = subprocess.check_output(
        shlex.split(review_line.removeprefix("Review with: ")), cwd=tmp_path, text=True
    )
    assert rev_b in diff_out
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["config_changes_allowed"] == [
        ".github/a",
        ".github/tool",
    ]


def test_a20_diff_relative_true_does_not_hide_local_or_parent_edits(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, project="sub")
    sub = repo / "sub"
    for rel in (".github/a", "sub/.github/b"):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("old\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")
    _git(repo, "config", "diff.relative", "true")

    (sub / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\nmax_file_loc = 300\n', encoding="utf-8"
    )
    rc, _, _ = _approve(sub, "main")
    assert rc == 0

    (repo / ".github/a").write_text("new-parent\n", encoding="utf-8")
    (sub / ".github/b").write_text("new-local\n", encoding="utf-8")
    _commit(repo)

    assert main(["check", str(sub), "--base", "main", "--protect-configs", "--json"]) == 1
    wide = json.loads(capsys.readouterr().out)
    assert {v["path"] for v in wide["violations"]} == {
        "../.github/a",
        ".github/b",
        "slop-guard.toml",
        "slop-guard.approval",
    }

    assert main(["check", str(sub), "--base", "main", "--json"]) == 1
    narrow = json.loads(capsys.readouterr().out)
    assert {v["path"] for v in narrow["violations"]} == {"slop-guard.toml", "slop-guard.approval"}

    rc_re, out_re, _ = _approve(sub, "main")
    assert rc_re == 0
    review_line = next(line for line in out_re.splitlines() if line.startswith("Review with: "))
    assert "--no-relative" in review_line
    diff_out = subprocess.check_output(
        shlex.split(review_line.removeprefix("Review with: ")), cwd=tmp_path, text=True
    )
    assert "new-parent" in diff_out
    assert "new-local" in diff_out


def test_a20_review_command_shows_diff_for_pathspec_magic_names(tmp_path: Path):
    repo = _make_repo(tmp_path)
    for rel in (":x/.gitignore", "a[1]/.gitignore"):
        p = repo / rel
        p.parent.mkdir(parents=True)
        p.write_text("old\n", encoding="utf-8")
    _commit(repo)

    (repo / ":x/.gitignore").write_text("new-colon\n", encoding="utf-8")
    (repo / "a[1]/.gitignore").write_text("new-bracket\n", encoding="utf-8")
    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    review_line = next(line for line in out.splitlines() if line.startswith("Review with: "))
    assert "git --literal-pathspecs -C " in review_line
    assert ":(literal)" not in review_line
    diff_out = subprocess.check_output(
        shlex.split(review_line.removeprefix("Review with: ")), cwd=tmp_path, text=True
    )
    assert "+new-colon" in diff_out
    assert "+new-bracket" in diff_out


def test_a14_mode_only_change_and_symlink_same_bytes(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path)
    (repo / "scripts").mkdir()
    gate = repo / "scripts/check.sh"
    gate.write_text("echo ok\n", encoding="utf-8")
    (repo / ".github").mkdir()
    same = repo / ".github/same"
    same.write_text("target", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    gate.chmod(0o755)
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        "scripts/check.sh"
    }

    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert "modified" in out
    assert main(args) == 0
    capsys.readouterr()

    (repo / ".github/extra").write_text("x\n", encoding="utf-8")
    rc2, _, _ = _approve(repo, "main")
    assert rc2 == 0
    assert main(args) == 0
    capsys.readouterr()

    gate.chmod(0o644)
    assert main(args) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        ".github/extra",
        "slop-guard.approval",
    }

    (repo / ".github/extra").unlink()
    (repo / "slop-guard.approval").unlink()
    same.unlink()
    same.symlink_to("target")
    _, _, rows_link, _ = collect_protected_diff(repo, "main")
    assert len(rows_link) == 1
    assert rows_link[0].path == ".github/same"
    assert rows_link[0].base.startswith("100644:")
    assert rows_link[0].head.startswith("120000:")
    assert rows_link[0].base.split(":")[1] == rows_link[0].head.split(":")[1]


def test_a14_a23_core_filemode_false_only_inherits_regular_index_bit(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path)
    (repo / "scripts").mkdir()
    gate = repo / "scripts/check.sh"
    gate.write_text("echo ok\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")
    _git(repo, "config", "core.fileMode", "false")

    gate.chmod(0o755)
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()
    assert collect_protected_diff(repo, "main")[2] == ()

    _git(repo, "update-index", "--chmod=+x", "scripts/check.sh")
    _, _, rows_idx, _ = collect_protected_diff(repo, "main")
    assert len(rows_idx) == 1
    assert rows_idx[0].head.startswith("100755:")

    _git(repo, "update-index", "--chmod=-x", "scripts/check.sh")
    (repo / ".github").mkdir()
    sym = repo / ".github/sym"
    sym.symlink_to("x")
    _commit(repo)
    _git(repo, "branch", "-f", "main", "HEAD")
    sym.unlink()
    sym.write_text("x", encoding="utf-8")
    _, _, rows_type, _ = collect_protected_diff(repo, "main")
    assert len(rows_type) == 1
    assert rows_type[0].base.startswith("120000:")
    assert rows_type[0].head.startswith("100644:")


def test_a15_base_tree_replaced_by_file_or_submodule(tmp_path: Path):
    _, (rev_a, _) = _make_tool_repo(tmp_path)
    repo = _make_repo(tmp_path)
    (repo / ".github/d").mkdir(parents=True)
    (repo / ".github/d/f").write_text("orig\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/d/f").unlink()
    (repo / ".github/d").rmdir()
    (repo / ".github/d").write_text("leaf\n", encoding="utf-8")
    _, _, rows_leaf, _ = collect_protected_diff(repo, "main")
    by_path = {r.path: r for r in rows_leaf}
    assert by_path[".github/d"].base == "-"
    assert by_path[".github/d"].status == "added"
    assert by_path[".github/d/f"].head == "-"
    assert by_path[".github/d/f"].status == "deleted"

    (repo / ".github/d").unlink()
    _git(repo, "rm", "-rf", "--cached", ".github/d")
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{rev_a},.github/d")
    (repo / ".github/d").mkdir()
    _, _, rows_empty, digest_empty = collect_protected_diff(repo, "main")

    (repo / ".github/d/f").write_text("orig\n", encoding="utf-8")
    _, _, rows_same, digest_same = collect_protected_diff(repo, "main")

    (repo / ".github/d/f").write_text("changed\n", encoding="utf-8")
    _, _, rows_diff, digest_diff = collect_protected_diff(repo, "main")

    assert rows_empty == rows_same == rows_diff
    assert digest_empty == digest_same == digest_diff
    sub_by_path = {r.path: r for r in rows_empty}
    assert sub_by_path[".github/d"].base == "-"
    assert sub_by_path[".github/d"].head == f"160000:{rev_a}"
    assert sub_by_path[".github/d/f"].head == "-"


def test_a15_former_gitlink_replaced_by_regular_file_uses_worktree(tmp_path: Path, capsys):
    _, (rev_a, _) = _make_tool_repo(tmp_path)
    repo = _make_repo(tmp_path)
    (repo / ".github/tool").mkdir(parents=True)
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{rev_a},.github/tool")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    _git(repo, "rm", "-f", "--cached", ".github/tool")
    (repo / ".github/tool").rmdir()
    (repo / ".github/tool").write_text("unstaged\n", encoding="utf-8")
    rc_un, _, _ = _approve(repo, "main")
    assert rc_un == 0
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()

    _git(repo, "add", ".github/tool")
    (repo / ".github/tool").write_text("revised\n", encoding="utf-8")
    assert main(args) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        ".github/tool",
        "slop-guard.approval",
    }

    rc_st, _, _ = _approve(repo, "main")
    assert rc_st == 0
    assert main(args) == 0
    capsys.readouterr()

    (repo / ".github/tool").write_text("after-approval\n", encoding="utf-8")
    assert main(args) == 1
    assert "slop-guard.approval" in {
        v["path"] for v in json.loads(capsys.readouterr().out)["violations"]
    }


def test_a15_unmerged_submodule_only_errors_when_needed(tmp_path: Path, capsys):
    _, (rev_a, rev_b) = _make_tool_repo(tmp_path)
    repo = _make_repo(tmp_path)
    for rel in ("unprotected/sub", ".github/sub"):
        (repo / rel).mkdir(parents=True)
        _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{rev_a},{rel}")
    _commit(repo)

    _git(repo, "rm", "--cached", "unprotected/sub")
    conflict = (
        f"160000 {rev_a} 1\tunprotected/sub\n"
        f"160000 {rev_b} 2\tunprotected/sub\n"
        f"160000 {rev_a} 3\tunprotected/sub\n"
    )
    subprocess.run(
        ["git", "update-index", "--index-info"],
        cwd=repo,
        input=conflict,
        text=True,
        check=True,
    )
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    capsys.readouterr()

    _git(repo, "rm", "--cached", ".github/sub")
    prot_conflict = (
        f"160000 {rev_a} 1\t.github/sub\n"
        f"160000 {rev_b} 2\t.github/sub\n"
        f"160000 {rev_a} 3\t.github/sub\n"
    )
    subprocess.run(
        ["git", "update-index", "--index-info"],
        cwd=repo,
        input=prot_conflict,
        text=True,
        check=True,
    )
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 2
    assert "Unmerged submodule" in json.loads(capsys.readouterr().out)["error"]


def test_a18_bom_malformed_and_permission_bits_ignore_umask(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path)
    _commit(repo)
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("v1\n", encoding="utf-8")

    old_umask = os.umask(0o077)
    try:
        rc, _, _ = _approve(repo, "main")
        assert rc == 0
    finally:
        os.umask(old_umask)

    record = repo / "slop-guard.approval"
    assert stat.S_IMODE(record.stat().st_mode) == 0o644

    record.chmod(0o600)
    (repo / ".github/a").write_text("v2\n", encoding="utf-8")
    old_umask = os.umask(0o022)
    try:
        rc2, _, _ = _approve(repo, "main")
        assert rc2 == 0
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE(record.stat().st_mode) == 0o600

    bom_bytes = b"\xef\xbb\xbf" + record.read_bytes()
    record.write_bytes(bom_bytes)
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 1
    by_path = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert "cannot be read" in by_path["slop-guard.approval"]["message"]

    with pytest.raises(ValueError, match="byte order mark"):
        _approve(repo, "main")
    assert record.read_bytes() == bom_bytes

    (repo / ".github/a").unlink()
    assert main(args) == 0
    capsys.readouterr()


def test_a23_in_repo_symlink_checked_root_and_record_exemption_boundary(
    tmp_path: Path, monkeypatch, capsys
):
    repo = _make_repo(tmp_path, project="sub")
    sub = repo / "sub"
    (sub / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\nprotected_paths = [".github", "slop-guard.approval"]\n',
        encoding="utf-8",
    )
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (sub / ".github").mkdir()
    (sub / ".github/a").write_text("a\n", encoding="utf-8")
    (sub / ".github/slop-guard.approval").write_text("nested\n", encoding="utf-8")
    (repo / "slop-guard.approval").write_text("root-level\n", encoding="utf-8")

    alias = repo / "alias"
    alias.symlink_to("sub", target_is_directory=True)

    rc, _, _ = _approve(alias, "main")
    assert rc == 0
    assert (sub / "slop-guard.approval").is_file()
    record_data = tomllib.loads((sub / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record_data["python"]["paths"] == [
        "../slop-guard.approval",
        ".github/a",
        ".github/slop-guard.approval",
    ]

    args = ["check", str(alias), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["config_changes_allowed"] == [
        "../slop-guard.approval",
        ".github/a",
        ".github/slop-guard.approval",
    ]

    monkeypatch.chdir(alias)
    monkeypatch.setenv("PWD", str(alias))
    assert main(["check", ".", "--base", "main", "--protect-configs", "--json"]) == 0
    capsys.readouterr()

    external = tmp_path / "external"
    (external / "child").mkdir(parents=True)
    _git(external, "init", "-b", "main")
    (repo / "escape").symlink_to(external / "child", target_is_directory=True)
    assert main(["check", str(repo / "escape/.."), "--json"]) == 2
    assert "symlink" in json.loads(capsys.readouterr().out)["error"]
    assert main(["approve", str(repo / "escape/.."), "--base", "main"]) == 2
    assert "symlink" in capsys.readouterr().err

    assert git_entry_at_commit(repo, "main", ".github") == "-"
    assert git_worktree_entry(repo, ".github") == "-"
