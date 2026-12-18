"""Regression tests for final review fixes and amendments A30, A31, and A32."""

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

from slop_guard.approval import ApproveStreams, collect_protected_diff, run_approve
from slop_guard.approval_record import ManifestRow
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


def _make_repo(tmp_path: Path, name: str = "repo", *, policy: str | None = "[python]\n") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Owner")
    _git(repo, "config", "user.email", "owner@example.com")
    (repo / "src").mkdir()
    (repo / "src/a.py").write_text("X = 1\n", encoding="utf-8")
    if policy is not None:
        (repo / "slop-guard.toml").write_text(policy, encoding="utf-8")
    return repo


def _run_cli_subprocess(
    *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "slop_guard.cli", *args],
        capture_output=True,
        check=False,
        env=env,
    )


def _stage_conflict(repo: Path, rel: str, mode: str, oid: str) -> None:
    entries = "".join(f"{mode} {oid} {stage}\t{rel}\n" for stage in (1, 2, 3))
    subprocess.run(
        ["git", "update-index", "--index-info"],
        cwd=repo,
        input=entries,
        text=True,
        check=True,
    )


def _clone_and_check(repo: Path, dest: Path, *, expected_rc: int) -> dict[str, object]:
    subprocess.run(["git", "clone", "-q", str(repo), str(dest)], check=True)
    assert _git(dest, "status", "--porcelain") == ""
    proc = _run_cli_subprocess(
        "check", str(dest), "--base", "origin/main", "--protect-configs", "--json"
    )
    assert proc.returncode == expected_rc
    return json.loads(proc.stdout.decode("utf-8"))


def test_a32_submodule_excluded_only_from_w_not_ordinary_scans(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, name="gitlink-scan")
    (repo / ".github").mkdir()
    base_sha = _commit(repo)
    _git(repo, "switch", "-c", "feat")
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{base_sha},vendor")
    _git(repo, "commit", "-m", "add gitlink")
    (repo / "vendor/tests").mkdir(parents=True)
    (repo / "vendor/tests/test_bad.py").write_text("bad :\n", encoding="utf-8")

    plain = ["check", str(repo), "--json"]
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(plain) == 1
    plain_before = json.loads(capsys.readouterr().out)
    assert [(v["rule"], v["path"]) for v in plain_before["violations"]] == [
        ("syntax-error", "vendor/tests/test_bad.py")
    ]
    assert main(wide) == 0
    assert json.loads(capsys.readouterr().out)["policy_source"] == "base"

    (repo / ".github/a").write_text("x", encoding="utf-8")
    _, _, rows_pop, digest_pop = collect_protected_diff(repo, "main")
    assert [r.path for r in rows_pop] == [".github/a"]
    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert "vendor/tests/" not in out

    assert main(plain) == 1
    plain_after = json.loads(capsys.readouterr().out)
    assert [(v["rule"], v["path"]) for v in plain_after["violations"]] == [
        ("syntax-error", "vendor/tests/test_bad.py")
    ]
    assert main(wide) == 1
    approved = json.loads(capsys.readouterr().out)
    assert approved["policy_source"] == "head"
    assert approved["config_changes_allowed"] == [".github/a"]
    assert [(v["rule"], v["path"]) for v in approved["violations"]] == [
        ("syntax-error", "vendor/tests/test_bad.py")
    ]

    shutil.rmtree(repo / "vendor")
    _, _, rows_absent, digest_absent = collect_protected_diff(repo, "main")
    assert rows_absent == rows_pop
    assert digest_absent == digest_pop
    assert main(wide) == 0
    absent_payload = json.loads(capsys.readouterr().out)
    assert absent_payload["policy_source"] == "head"
    assert absent_payload["config_changes_allowed"] == [".github/a"]


def test_a32_initialized_submodule_plain_scan_keeps_syntax_and_embedded_git(tmp_path: Path, capsys):
    sub = tmp_path / "sub"
    sub.mkdir()
    _git(sub, "init", "-b", "main")
    _git(sub, "config", "user.name", "Owner")
    _git(sub, "config", "user.email", "owner@example.com")
    (sub / "tests").mkdir()
    (sub / "tests/test_a.py").write_text("bad :\n", encoding="utf-8")
    (sub / "pkg/src").mkdir(parents=True)
    (sub / "pkg/pyproject.toml").write_text('[project]\nname = "pkg"\n', encoding="utf-8")
    (sub / "pkg/src/m.py").write_text("also bad :\n", encoding="utf-8")
    _commit(sub, "sub")

    repo = _make_repo(tmp_path, name="super-invalid")
    (repo / ".github").mkdir()
    _git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    assert main(["check", str(repo), "--json"]) == 1
    violations = json.loads(capsys.readouterr().out)["violations"]
    assert {(v["rule"], v["path"]) for v in violations} == {
        ("no-embedded-git-repo", "vendor"),
        ("syntax-error", "vendor/pkg/src/m.py"),
        ("syntax-error", "vendor/tests/test_a.py"),
    }

    (repo / ".github/a").write_text("x", encoding="utf-8")
    _, _, rows_pop, digest_pop = collect_protected_diff(repo, "main")
    assert [r.path for r in rows_pop] == [".github/a"]
    _git(repo, "submodule", "deinit", "-f", "vendor")
    _, _, rows_absent, digest_absent = collect_protected_diff(repo, "main")
    assert rows_absent == rows_pop
    assert digest_absent == digest_pop


def test_a32_check_ignore_stderr_preserved_outside_w_and_discarded_in_w(tmp_path: Path):
    repo = _make_repo(tmp_path, name="unreadable-ignore")
    (repo / ".gitignore").write_text("src/a.py\n", encoding="utf-8")
    _git(repo, "add", "-f", ".")
    _git(repo, "commit", "-m", "base")

    readable = _run_cli_subprocess("check", str(repo), "--json")
    assert readable.returncode == 1
    assert json.loads(readable.stdout.decode("utf-8"))["violations"][0]["rule"] == (
        "tracked-gitignored-file"
    )

    ignore = repo / ".gitignore"
    ignore.chmod(0o000)
    try:
        unreadable = _run_cli_subprocess("check", str(repo), "--json")
        assert unreadable.returncode == 0
        assert b"unable to access '.gitignore'" in unreadable.stderr
    finally:
        ignore.chmod(0o644)

    real_git = shutil.which("git")
    assert real_git is not None
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_git = fake_bin / "git"
    fake_git.write_text(
        "#!/bin/sh\n"
        'for arg do\n  if test "$arg" = check-ignore; then\n'
        '    echo "check-ignore failed" >&2\n    exit 128\n  fi\ndone\n'
        f'exec "{real_git}" "$@"\n',
        encoding="utf-8",
    )
    fake_git.chmod(fake_git.stat().st_mode | stat.S_IXUSR)
    fake_env = {**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"}
    for args in (
        ("check", str(repo), "--json"),
        ("check", str(repo), "--base", "main", "--json"),
    ):
        failed = _run_cli_subprocess(*args, env=fake_env)
        assert failed.returncode == 2
        assert b"check-ignore failed" in failed.stderr
        assert (
            "Incomplete git check-ignore response"
            in json.loads(failed.stdout.decode("utf-8"))["error"]
        )

    dangling = _make_repo(tmp_path, name="approved-dangling-ignore")
    (dangling / ".github").mkdir()
    (dangling / ".gitignore").symlink_to("absent")
    _commit(dangling)
    _git(dangling, "switch", "-c", "feat")
    (dangling / ".github/a").write_text("x", encoding="utf-8")
    rc, _, _ = _approve(dangling, "main")
    assert rc == 0
    approved = _run_cli_subprocess(
        "check", str(dangling), "--base", "main", "--protect-configs", "--json"
    )
    assert approved.returncode == 1
    assert b"unable to access" not in approved.stderr
    assert b"Approved by slop-guard.approval: .github/a." in approved.stderr
    payload = json.loads(approved.stdout.decode("utf-8"))
    assert payload["policy_source"] == "head"
    assert [v["rule"] for v in payload["violations"]] == ["escaping-symlink"]


def test_a30_unmerged_index_entry_absent_or_directory_errors_on_protected_paths(
    tmp_path: Path, capsys
):
    repo = _make_repo(tmp_path, name="unmerged-absent", policy='[python]\nsource_roots = ["src"]\n')
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    (repo / "notes.txt").write_text("note\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    blob_a = _git(repo, "rev-parse", "main:.github/a")
    _git(repo, "rm", "-f", ".github/a")
    _stage_conflict(repo, ".github/a", "100644", blob_a)

    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(wide) == 2
    err_check = json.loads(capsys.readouterr().out)["error"]
    assert "Unmerged index entry" in err_check
    assert ".github/a" in err_check
    assert main(["approve", str(repo), "--base", "main"]) == 2
    err_approve = capsys.readouterr().err
    assert "Unmerged index entry" in err_approve
    assert ".github/a" in err_approve

    (repo / ".github/a").mkdir(parents=True)
    assert main(wide) == 2
    assert ".github/a" in json.loads(capsys.readouterr().out)["error"]
    (repo / ".github/a").rmdir()

    _git(repo, "rm", "--cached", "-f", ".github/a")
    _stage_conflict(repo, ".github/a", "120000", blob_a)
    assert main(wide) == 2
    assert ".github/a" in json.loads(capsys.readouterr().out)["error"]

    (repo / ".github").mkdir(exist_ok=True)
    (repo / ".github/a").write_text("resolved-on-disk\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    assert main(wide) == 0
    assert json.loads(capsys.readouterr().out)["policy_source"] == "head"

    _git(repo, "add", ".github/a")
    blob_note = _git(repo, "rev-parse", "main:notes.txt")
    _git(repo, "rm", "-f", "notes.txt")
    _stage_conflict(repo, "notes.txt", "100644", blob_note)
    assert main(wide) == 0
    assert json.loads(capsys.readouterr().out)["policy_source"] == "head"


def test_a30_unmerged_absent_w_only_path_falls_back_in_check_and_errors_in_approve(
    tmp_path: Path, capsys
):
    repo = _make_repo(tmp_path, name="unmerged-w-only", policy='[python]\nsource_roots = ["src"]\n')
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/a").write_text("new\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    blob_a = _git(repo, "rev-parse", "main:.github/a")
    _git(repo, "rm", "-f", ".github/a")
    _stage_conflict(repo, ".github/a", "100644", blob_a)

    narrow = ["check", str(repo), "--base", "main", "--json"]
    assert main(narrow) == 0
    narrow_data = json.loads(capsys.readouterr().out)
    assert narrow_data["policy_source"] == "base"
    assert narrow_data["violations"] == []

    assert main(["approve", str(repo), "--base", "main"]) == 2
    err = capsys.readouterr().err
    assert "Unmerged index entry" in err
    assert ".github/a" in err


def test_a31_ignored_test_file_no_root_row_and_matches_fresh_clone(tmp_path: Path):
    repo = _make_repo(tmp_path, name="ignored-test")
    (repo / ".github").mkdir()
    (repo / ".gitignore").write_text("out/\nsingle/test_gen.py\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / "out/tests").mkdir(parents=True)
    (repo / "out/tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    (repo / "single").mkdir()
    (repo / "single/test_gen.py").write_text("assert True\n", encoding="utf-8")
    (repo / "selfign/tests").mkdir(parents=True)
    (repo / "selfign/.gitignore").write_text("*\n", encoding="utf-8")
    (repo / "selfign/tests/test_b.py").write_text("assert True\n", encoding="utf-8")
    (repo / ".github/a").write_text("x", encoding="utf-8")

    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert "out/tests/" not in out
    assert "selfign/tests/" not in out
    record = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"]["paths"] == [".github/a"]
    _commit(repo, "approved gate with ignored tests")

    local = _run_cli_subprocess("check", str(repo), "--base", "main", "--protect-configs", "--json")
    assert local.returncode == 0
    local_data = json.loads(local.stdout.decode("utf-8"))
    assert local_data["policy_source"] == "head"
    assert local_data["config_changes_allowed"] == [".github/a"]

    clone_data = _clone_and_check(repo, tmp_path / "ignored-clone", expected_rc=0)
    assert clone_data["policy_source"] == "head"
    assert clone_data["config_changes_allowed"] == [".github/a"]

    nopol = _make_repo(tmp_path, name="ignored-no-policy", policy=None)
    (nopol / ".gitignore").write_text("out/\n", encoding="utf-8")
    _commit(nopol)
    _git(nopol, "switch", "-c", "feat")
    (nopol / "out/tests").mkdir(parents=True)
    (nopol / "out/tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    rc_np, out_np, _ = _approve(nopol, "main")
    assert rc_np == 0
    assert out_np == "No protected changes to approve.\n"
    assert not (nopol / "slop-guard.approval").exists()


def test_a31_empty_new_tests_dir_no_root_row_and_matches_fresh_clone(tmp_path: Path):
    repo = _make_repo(tmp_path, name="empty-new-tests")
    (repo / ".github").mkdir()
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / "tests").mkdir()
    (repo / ".github/a").write_text("x", encoding="utf-8")

    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert "new root" not in out
    assert "removed root" not in out
    record = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"]["paths"] == [".github/a"]
    _commit(repo, "approved gate with empty tests dir")

    local = _run_cli_subprocess("check", str(repo), "--base", "main", "--protect-configs", "--json")
    assert local.returncode == 0
    local_data = json.loads(local.stdout.decode("utf-8"))
    assert local_data["policy_source"] == "head"
    assert local_data["config_changes_allowed"] == [".github/a"]

    clone_data = _clone_and_check(repo, tmp_path / "empty-tests-clone", expected_rc=0)
    assert clone_data["policy_source"] == "head"
    assert clone_data["config_changes_allowed"] == [".github/a"]


def test_a31_emptied_test_root_agrees_with_fresh_clone(tmp_path: Path):
    test_repo = _make_repo(tmp_path, name="emptied-test-root")
    (test_repo / ".github").mkdir()
    (test_repo / "tests").mkdir()
    (test_repo / "tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    _commit(test_repo)
    _git(test_repo, "switch", "-c", "feat")

    _git(test_repo, "rm", "tests/test_a.py")
    (test_repo / "tests").mkdir(exist_ok=True)
    (test_repo / ".github/a").write_text("x", encoding="utf-8")
    rc_t, out_t, _ = _approve(test_repo, "main")
    assert rc_t == 0
    assert "tests/" not in out_t
    _commit(test_repo, "empty test root with gate")
    (test_repo / "tests").mkdir(exist_ok=True)

    local_t = _run_cli_subprocess(
        "check", str(test_repo), "--base", "main", "--protect-configs", "--json"
    )
    assert local_t.returncode == 1
    local_t_data = json.loads(local_t.stdout.decode("utf-8"))
    clone_t_data = _clone_and_check(test_repo, tmp_path / "emptied-test-clone", expected_rc=1)
    for data in (local_t_data, clone_t_data):
        assert data["policy_source"] == "head"
        assert data["config_changes_allowed"] == [".github/a"]
        violations = data["violations"]
        assert isinstance(violations, list)
        assert [(v["rule"], v["path"]) for v in violations] == [("missing-test-tree", "tests")]


def test_a31_emptied_source_root_agrees_with_fresh_clone(tmp_path: Path):
    src_repo = _make_repo(
        tmp_path,
        name="emptied-source-root",
        policy='[python]\nallowed_tool_configs = ["slop-guard.toml", "g/pyproject.toml"]\n',
    )
    (src_repo / ".github").mkdir()
    (src_repo / ".gitignore").write_text("*.ignored.py\n", encoding="utf-8")
    (src_repo / "g/src").mkdir(parents=True)
    (src_repo / "g/pyproject.toml").write_text('[project]\nname = "g"\n', encoding="utf-8")
    (src_repo / "g/src/m.py").write_text("M = 1\n", encoding="utf-8")
    _commit(src_repo)
    _git(src_repo, "switch", "-c", "feat")

    _git(src_repo, "rm", "g/src/m.py")
    (src_repo / "g/src").mkdir(exist_ok=True)
    (src_repo / "g/src/local.ignored.py").write_text("IGNORED = 1\n", encoding="utf-8")
    (src_repo / ".github/a").write_text("x", encoding="utf-8")

    _, _, rows_s, _ = collect_protected_diff(src_repo, "main")
    assert ManifestRow("g/src/", "source", "-") in rows_s
    rc_s, out_s, _ = _approve(src_repo, "main")
    assert rc_s == 0
    assert "removed root  g/src/ (source)" in out_s
    _commit(src_repo, "emptied source root with gate")

    local_s = _run_cli_subprocess(
        "check", str(src_repo), "--base", "main", "--protect-configs", "--json"
    )
    assert local_s.returncode == 0
    local_s_data = json.loads(local_s.stdout.decode("utf-8"))
    (src_repo / "g/src/local.ignored.py").unlink()
    local_empty = _run_cli_subprocess(
        "check", str(src_repo), "--base", "main", "--protect-configs", "--json"
    )
    assert local_empty.returncode == 0
    local_empty_data = json.loads(local_empty.stdout.decode("utf-8"))
    clone_s_data = _clone_and_check(src_repo, tmp_path / "emptied-source-clone", expected_rc=0)
    for data in (local_s_data, local_empty_data, clone_s_data):
        assert data["policy_source"] == "head"
        assert data["config_changes_allowed"] == [".github/a", "g/src/"]
        assert data["violations"] == []


def test_a31_working_gitignore_edit_and_forced_tracked_file_match_clone(tmp_path: Path):
    repo = _make_repo(tmp_path, name="gitignore-edit-w")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".gitignore").write_text("out/\n", encoding="utf-8")
    (repo / "out/tests").mkdir(parents=True)
    (repo / "out/tests/test_a.py").write_text("assert True\n", encoding="utf-8")

    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert "out/tests/" not in out
    _commit(repo, "ignore out")

    local = _run_cli_subprocess("check", str(repo), "--base", "main", "--protect-configs", "--json")
    assert local.returncode == 0
    assert json.loads(local.stdout.decode("utf-8"))["config_changes_allowed"] == [".gitignore"]
    clone = _clone_and_check(repo, tmp_path / "gitignore-edit-clone", expected_rc=0)
    assert clone["config_changes_allowed"] == [".gitignore"]

    _git(repo, "add", "-f", "out/tests/test_a.py")
    _, _, rows_forced, _ = collect_protected_diff(repo, "main")
    assert ManifestRow("out/tests/", "-", "test") in rows_forced


def test_a31_subdirectory_root_gitignore_and_unstaged_deletion(tmp_path: Path):
    repo = tmp_path / "subdir-w"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Owner")
    _git(repo, "config", "user.email", "owner@example.com")
    (repo / ".gitignore").write_text("sub/out/\n", encoding="utf-8")
    (repo / "sub/src").mkdir(parents=True)
    (repo / "sub/src/a.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "sub/g/src").mkdir(parents=True)
    (repo / "sub/g/pyproject.toml").write_text('[project]\nname = "g"\n', encoding="utf-8")
    (repo / "sub/g/src/m.py").write_text("M = 1\n", encoding="utf-8")
    (repo / "sub/slop-guard.toml").write_text(
        '[python]\nallowed_tool_configs = ["slop-guard.toml", "g/pyproject.toml"]\n',
        encoding="utf-8",
    )
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / "sub/out/tests").mkdir(parents=True)
    (repo / "sub/out/tests/test_ignored.py").write_text("assert True\n", encoding="utf-8")
    (repo / "sub/g/src/m.py").unlink()
    _, _, rows, _ = collect_protected_diff(repo / "sub", "main")
    assert rows == (ManifestRow("g/src/", "source", "-"),)
