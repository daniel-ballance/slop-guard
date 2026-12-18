"""Regression tests for approval-record amendments A6, A9, A10, A11, A12, and A13."""

import io
import json
import os
import pty
import select
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from slop_guard.approval import ApproveStreams, run_approve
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


def test_a6_review_command_works_from_checked_root_with_parent_paths(tmp_path: Path):
    repo = _make_repo(tmp_path, project="sub")
    sub = repo / "sub"
    for rel in (".github/a", "sub/.github/a"):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("orig\n", encoding="utf-8")
    _commit(repo)

    (repo / ".github/a").write_text("root-new\n", encoding="utf-8")
    (sub / ".github/a").write_text("sub-new\n", encoding="utf-8")
    rc, out, _ = _approve(sub, "main")
    assert rc == 0
    lines = out.splitlines()
    review_line = next(line for line in lines if line.startswith("Review with: "))
    expected_prefix = (
        f"Review with: git --literal-pathspecs -C {shlex.quote(str(sub.resolve()))} "
        "diff --no-relative --ignore-submodules=none main -- "
    )
    assert review_line == f"{expected_prefix}../.github/a .github/a"
    assert lines[lines.index(review_line) + 1] == (
        "Read any untracked files directly. Git diff omits them."
    )

    cmd = shlex.split(review_line.removeprefix("Review with: "))
    diff_out = subprocess.check_output(cmd, cwd=tmp_path, text=True)
    assert "root-new" in diff_out
    assert "sub-new" in diff_out


def test_a9_record_consulted_when_n_empty_for_head_only_protected_member(tmp_path: Path, capsys):
    repo = tmp_path / "ws"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Owner")
    _git(repo, "config", "user.email", "owner@example.com")
    (repo / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n', encoding="utf-8"
    )
    (repo / "packages/a/src").mkdir(parents=True)
    (repo / "packages/a/pyproject.toml").write_text('[project]\nname = "a"\n', encoding="utf-8")
    (repo / "packages/a/src/a.py").write_text("A = 1\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / "packages/b/src").mkdir(parents=True)
    (repo / "packages/b/pyproject.toml").write_text('[project]\nname = "b"\n', encoding="utf-8")
    (repo / "packages/b/src/b.py").write_text("B = 1\n", encoding="utf-8")

    narrow = ["check", str(repo), "--base", "main", "--json"]
    assert main(narrow) == 1
    blocked = json.loads(capsys.readouterr().out)
    assert [v["rule"] for v in blocked["violations"]] == ["no-shadow-tool-config"]

    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    assert main(narrow) == 0
    out = capsys.readouterr()
    approved = json.loads(out.out)
    assert approved["policy_source"] == "head"
    assert approved["config_changes_allowed"] == [
        "packages/b/pyproject.toml",
        "packages/b/src/",
    ]
    assert "Approved by slop-guard.approval: packages/b/pyproject.toml, packages/b/src/." in out.err

    (repo / "packages/b/pyproject.toml").write_text('[project]\nname = "b2"\n', encoding="utf-8")
    assert main(narrow) == 1
    stale = json.loads(capsys.readouterr().out)
    assert stale["policy_source"] == "base"
    assert [v["rule"] for v in stale["violations"]] == ["no-shadow-tool-config"]


def test_a9_gitignore_edit_does_not_hide_untracked_protected_files_from_w(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path)
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".gitignore").write_text(".github/\nhidden/\n", encoding="utf-8")
    (repo / ".github/workflows").mkdir(parents=True)
    (repo / ".github/workflows/x.yml").write_text("name: ci\n", encoding="utf-8")
    (repo / "hidden").mkdir()
    (repo / "hidden/ruff.toml").write_text("line-length = 100\n", encoding="utf-8")

    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert ".github/workflows/x.yml" in out
    assert ".gitignore" in out
    assert "hidden/ruff.toml" in out

    record = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"]["paths"] == [
        ".github/workflows/x.yml",
        ".gitignore",
        "hidden/ruff.toml",
    ]
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()

    (repo / ".github/workflows/x.yml").write_text("name: altered\n", encoding="utf-8")
    assert main(args) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        ".github/workflows/x.yml",
        ".gitignore",
        "hidden/ruff.toml",
        "slop-guard.approval",
    }

    (repo / ".github/workflows/x.yml").write_text("name: ci\n", encoding="utf-8")
    assert main(args) == 0
    capsys.readouterr()

    (repo / "hidden/ruff.toml").write_text("line-length = 120\n", encoding="utf-8")
    assert main(args) == 1
    assert "slop-guard.approval" in {
        v["path"] for v in json.loads(capsys.readouterr().out)["violations"]
    }


def test_a10_deleting_base_inferred_source_root_under_approval_passes(tmp_path: Path, capsys):
    repo = tmp_path / "ws"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Owner")
    _git(repo, "config", "user.email", "owner@example.com")
    (repo / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n', encoding="utf-8"
    )
    (repo / "slop-guard.toml").write_text("[python]\nmax_file_loc = 350\n", encoding="utf-8")
    for pkg in ("a", "b"):
        (repo / f"packages/{pkg}/src").mkdir(parents=True)
        (repo / f"packages/{pkg}/pyproject.toml").write_text(
            f'[project]\nname = "{pkg}"\n', encoding="utf-8"
        )
        (repo / f"packages/{pkg}/src/{pkg}.py").write_text("X = 1\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    _git(repo, "rm", "-r", "packages/b")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0

    for extra in (["--protect-configs"], []):
        assert main(["check", str(repo), "--base", "main", *extra, "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["policy_source"] == "head"
        assert payload["config_changes_allowed"] == [
            "packages/b/pyproject.toml",
            "packages/b/src/",
        ]
        assert payload["violations"] == []


def test_a11_symlink_checked_root_works_for_check_and_approve(tmp_path: Path, monkeypatch, capsys):
    repo = _make_repo(tmp_path, project="sub")
    sub = repo / "sub"
    for rel in (".github/a", "sub/.github/a"):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("orig\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    link_sub = tmp_path / "link-sub"
    link_sub.symlink_to(sub, target_is_directory=True)

    (repo / ".github/a").write_text("root-edit\n", encoding="utf-8")
    (sub / ".github/a").write_text("sub-edit\n", encoding="utf-8")

    assert main(["approve", str(link_sub), "--base", "main"]) == 2
    assert "interactive terminal" in capsys.readouterr().err

    rc, out, _ = _approve(link_sub, "main")
    assert rc == 0
    assert (
        f"git --literal-pathspecs -C {shlex.quote(str(sub.resolve()))} "
        "diff --no-relative --ignore-submodules=none main -- ../.github/a .github/a"
    ) in out
    assert (sub / "slop-guard.approval").is_file()

    args = ["check", str(link_sub), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["config_changes_allowed"] == ["../.github/a", ".github/a"]

    monkeypatch.chdir(link_sub)
    monkeypatch.setenv("PWD", str(link_sub))
    assert main(["check", ".", "--base", "main", "--protect-configs", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["config_changes_allowed"] == [
        "../.github/a",
        ".github/a",
    ]

    root_repo = _make_repo(tmp_path, name="root-repo")
    (root_repo / ".github").mkdir()
    (root_repo / ".github/a").write_text("orig\n", encoding="utf-8")
    _commit(root_repo)
    _git(root_repo, "switch", "-c", "feat")
    link_root = tmp_path / "link-root"
    link_root.symlink_to(root_repo, target_is_directory=True)
    (root_repo / ".github/a").write_text("changed\n", encoding="utf-8")

    assert main(["check", str(link_root), "--base", "main", "--protect-configs", "--json"]) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {".github/a"}
    rc_root, _, _ = _approve(link_root, "main")
    assert rc_root == 0
    assert main(["check", str(link_root), "--base", "main", "--protect-configs", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["config_changes_allowed"] == [".github/a"]


def test_a12_approve_prints_paths_and_review_command_in_utf8_order(tmp_path: Path):
    repo = _make_repo(tmp_path, project="sub")
    sub = repo / "sub"
    _commit(repo)

    (repo / ".github").mkdir()
    (repo / ".github/z").write_text("z\n", encoding="utf-8")
    (sub / ".github").mkdir()
    for name in ("😀", "ﬁ", "a"):
        (sub / ".github" / name).write_text("x\n", encoding="utf-8")

    expected = ["../.github/z", ".github/a", ".github/ﬁ", ".github/😀"]
    assert expected == sorted(expected, key=lambda s: s.encode("utf-8"))

    rc, out, _ = _approve(sub, "main")
    assert rc == 0
    listed = [line.split()[-1] for line in out.splitlines() if line.startswith("  ")]
    assert listed == expected
    review_line = next(line for line in out.splitlines() if line.startswith("Review with: "))
    expected_args = " ".join(shlex.quote(p) for p in expected)
    assert review_line.endswith(f" -- {expected_args}")
    record = tomllib.loads((sub / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"]["paths"] == expected


@pytest.mark.parametrize("mode", ["both_pipe", "stdin_pipe_stdout_pty", "stdin_pty_stdout_pipe"])
def test_a13_real_terminal_check_in_subprocess_rejects_non_tty(tmp_path: Path, mode: str):
    repo = _make_repo(tmp_path)
    _commit(repo)
    (repo / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\nmax_file_loc = 360\n')
    cmd = [sys.executable, "-m", "slop_guard.cli", "approve", str(repo), "--base", "main"]

    if mode == "both_pipe":
        proc = subprocess.run(cmd, input="approve\n", capture_output=True, text=True, check=False)
        rc, err = proc.returncode, proc.stderr
    else:
        master, slave = pty.openpty()
        try:
            stdin_arg = subprocess.PIPE if mode == "stdin_pipe_stdout_pty" else slave
            stdout_arg = slave if mode == "stdin_pipe_stdout_pty" else subprocess.PIPE
            with subprocess.Popen(
                cmd,
                stdin=stdin_arg,
                stdout=stdout_arg,
                stderr=subprocess.PIPE,
            ) as proc:
                os.close(slave)
                slave = -1
                if mode == "stdin_pipe_stdout_pty":
                    assert proc.stdin is not None
                    proc.stdin.write(b"approve\n")
                    proc.stdin.close()
                    while select.select([master], [], [], 0.2)[0]:
                        try:
                            if not os.read(master, 4096):
                                break
                        except OSError:
                            break
                else:
                    assert proc.stdout is not None
                    proc.stdout.read()
                assert proc.stderr is not None
                err = proc.stderr.read().decode("utf-8", errors="replace")
                rc = proc.wait(timeout=10)
        finally:
            if slave >= 0:
                os.close(slave)
            os.close(master)

    assert rc == 2
    assert "interactive terminal" in err
    assert not (repo / "slop-guard.approval").exists()


def test_a13_real_pty_approve_succeeds_in_subprocess(tmp_path: Path):
    repo = _make_repo(tmp_path)
    _commit(repo)
    (repo / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\nmax_file_loc = 360\n')
    cmd = [sys.executable, "-m", "slop_guard.cli", "approve", str(repo), "--base", "main"]

    master, slave = pty.openpty()
    try:
        with subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave) as proc:
            os.close(slave)
            slave = -1
            os.write(master, b"approve\n")
            chunks: list[bytes] = []
            while True:
                ready, _, _ = select.select([master], [], [], 2.0)
                if not ready:
                    if proc.poll() is not None:
                        break
                    continue
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                chunks.append(chunk)
            rc = proc.wait(timeout=10)
    finally:
        if slave >= 0:
            os.close(slave)
        os.close(master)

    output = b"".join(chunks).decode("utf-8", errors="replace")
    assert rc == 0
    assert "Commit slop-guard.approval" in output
    assert (repo / "slop-guard.approval").is_file()
    assert main(["check", str(repo), "--base", "main", "--protect-configs"]) == 0
