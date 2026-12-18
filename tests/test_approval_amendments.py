"""Regression tests for approval-record amendments A1 through A13."""

import errno
import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from slop_guard.approval import (
    ApproveStreams,
    collect_protected_diff,
    git_entry_at_commit,
    git_worktree_entry,
    run_approve,
)
from slop_guard.approval_record import (
    ApprovalTable,
    render_approval_record,
    write_approval_record,
)
from slop_guard.cli import main

TS_DIGEST = "sha256:" + "a" * 64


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


def test_a1_subproject_and_repo_root_same_name_do_not_collide(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, project="sub")
    sub = repo / "sub"
    for rel in (".github/a", "sub/.github/a", "uv.lock", "sub/uv.lock"):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("orig\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (sub / ".github/a").write_text("approved\n", encoding="utf-8")
    rc, _, _ = _approve(sub, "main")
    assert rc == 0
    _commit(repo)

    (repo / ".github/a").write_text("different\n", encoding="utf-8")
    _commit(repo)
    args = ["check", str(sub), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 1
    blocked = json.loads(capsys.readouterr().out)
    assert {v["path"] for v in blocked["violations"]} == {
        "../.github/a",
        ".github/a",
        "slop-guard.approval",
    }

    (sub / ".github/a").write_text("orig\n", encoding="utf-8")
    (repo / ".github/a").write_text("approved\n", encoding="utf-8")
    assert main(args) == 1
    moved = json.loads(capsys.readouterr().out)
    assert {v["path"] for v in moved["violations"]} == {"../.github/a", "slop-guard.approval"}

    (sub / ".github/a").write_text("approved\n", encoding="utf-8")
    (repo / "uv.lock").write_text("root-lock\n", encoding="utf-8")
    (sub / "uv.lock").write_text("sub-lock\n", encoding="utf-8")
    rc, _, _ = _approve(sub, "main")
    assert rc == 0
    assert main(args) == 0
    ok_payload = json.loads(capsys.readouterr().out)
    assert ok_payload["config_changes_allowed"] == [
        "../.github/a",
        "../uv.lock",
        ".github/a",
        "uv.lock",
    ]


def test_a2_submodule_commit_changes_invalidate_digest(tmp_path: Path, capsys):
    submod = tmp_path / "submod"
    submod.mkdir()
    _git(submod, "init", "-b", "main")
    _git(submod, "config", "user.name", "Owner")
    _git(submod, "config", "user.email", "owner@example.com")
    commits: list[str] = []
    for rev in ("one", "two", "three"):
        (submod / "v.txt").write_text(f"{rev}\n", encoding="utf-8")
        commits.append(_commit(submod, f"rev {rev}"))

    repo = _make_repo(tmp_path)
    (repo / ".github/tool").mkdir(parents=True)
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commits[0]},.github/tool")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    _git(repo, "update-index", "--cacheinfo", f"160000,{commits[1]},.github/tool")
    _git(repo, "commit", "-m", "bump to B")
    _, _, rows_b, digest_b = collect_protected_diff(repo, "main")
    assert len(rows_b) == 1
    assert rows_b[0].base == f"160000:{commits[0]}"
    assert rows_b[0].head == f"160000:{commits[1]}"

    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    _commit(repo)
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()

    _git(repo, "update-index", "--cacheinfo", f"160000,{commits[2]},.github/tool")
    _git(repo, "commit", "-m", "bump to C")
    _, _, rows_c, digest_c = collect_protected_diff(repo, "main")
    assert rows_c[0].head == f"160000:{commits[2]}"
    assert digest_c != digest_b
    assert main(args) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        ".github/tool",
        "slop-guard.approval",
    }

    _git(repo, "rm", "--cached", ".github/tool")
    assert git_entry_at_commit(repo, "main", ".github/tool") == f"160000:{commits[0]}"
    assert git_worktree_entry(repo, ".github/tool") == "-"


def test_a2_symlink_raw_bytes_and_intermediate_symlink_directory(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, project="sub")
    sub = repo / "sub"
    (repo / ".github/d").mkdir(parents=True)
    (repo / ".github/dest").write_text("ok\n", encoding="utf-8")
    (repo / ".github/d/a").write_text("orig\n", encoding="utf-8")
    (repo / "outside").mkdir()
    (repo / "outside/a").write_text("outside-v1\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    link = repo / ".github/link"
    link.symlink_to("dest")
    rc, _, _ = _approve(sub, "main")
    assert rc == 0
    _commit(repo)

    link.unlink()
    link.symlink_to("dest/")
    _commit(repo)
    args = ["check", str(sub), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 1
    assert {v["path"] for v in json.loads(capsys.readouterr().out)["violations"]} == {
        "../.github/link",
        "slop-guard.approval",
    }

    link.unlink()
    link.symlink_to("./dest")
    expected_blob = (
        subprocess.check_output(
            ["git", "hash-object", "--no-filters", "--stdin"],
            cwd=repo,
            input=b"./dest",
        )
        .decode("ascii")
        .strip()
    )
    assert git_worktree_entry(repo, ".github/link") == f"120000:{expected_blob}"

    (repo / ".github/d/a").unlink()
    (repo / ".github/d").rmdir()
    (repo / ".github/d").symlink_to("../outside")
    _, _, rows, digest_before = collect_protected_diff(sub, "main")
    by_path = {row.path: row for row in rows}
    assert by_path["../.github/d/a"].head == "-"
    assert by_path["../.github/d/a"].status == "deleted"
    assert by_path["../.github/d"].base == "-"
    assert by_path["../.github/d"].status == "added"

    (repo / "outside/a").write_text("outside-v2\n", encoding="utf-8")
    _, _, _, digest_after = collect_protected_diff(sub, "main")
    assert digest_after == digest_before


@pytest.mark.parametrize("bad_char", ["\t", "\n", "\r", "\x7f", "\x01"])
def test_a3_control_chars_in_protected_paths_exit_2(tmp_path: Path, bad_char: str, capsys):
    repo = _make_repo(tmp_path)
    _commit(repo)
    (repo / ".github").mkdir()
    bad_name = f"a{bad_char}b"
    (repo / ".github" / bad_name).write_text("x\n", encoding="utf-8")
    _git(repo, "add", ".github")

    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 2
    check_err = json.loads(capsys.readouterr().out)["error"]
    assert "control characters" in check_err
    assert repr(f".github/{bad_name}") in check_err

    assert main(["approve", str(repo), "--base", "main"]) == 2
    approve_err = capsys.readouterr().err
    assert "control characters" in approve_err
    assert repr(f".github/{bad_name}") in approve_err


def test_a3_non_control_special_and_unicode_paths_succeed(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path)
    _commit(repo)
    (repo / ".github").mkdir()
    names = ("a b", 'q"u', "bs\\x", "café", "ﬁ", "😀")
    for name in names:
        (repo / ".github" / name).write_text(f"{name}\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["config_changes_allowed"] == sorted(
        (f".github/{name}" for name in names), key=lambda s: s.encode("utf-8")
    )


def test_a7_gitattributes_text_crlf_and_autocrlf_are_not_changes(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path)
    (repo / ".gitattributes").write_text("* text=auto\nslop-guard.toml text\n", encoding="utf-8")
    (repo / ".github").mkdir()
    (repo / ".github/a").write_bytes(b"old\n")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / "slop-guard.toml").write_bytes(b'[python]\r\nsource_roots = ["src"]\r\n')
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    capsys.readouterr()
    rc, out_empty, _ = _approve(repo, "main")
    assert rc == 0
    assert out_empty == "No protected changes to approve.\n"

    (repo / ".github/a").write_bytes(b"new\r\n")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    _commit(repo)
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()

    _git(repo, "config", "core.autocrlf", "true")
    (repo / "slop-guard.toml").unlink()
    _git(repo, "restore", "slop-guard.toml")
    assert b"\r\n" in (repo / "slop-guard.toml").read_bytes()
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["config_changes_allowed"] == [".github/a"]


def test_a7_repository_local_clean_filter_works(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path)
    (repo / ".gitattributes").write_text(".github/a filter=normal\n", encoding="utf-8")
    _git(repo, "config", "filter.normal.clean", "tr a-z A-Z")
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("OLD\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    capsys.readouterr()

    (repo / ".github/a").write_text("new\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    _commit(repo)
    assert _git(repo, "show", "HEAD:.github/a") == "NEW"
    (repo / ".github/a").unlink()
    _git(repo, "restore", ".github/a")
    assert (repo / ".github/a").read_text(encoding="utf-8") == "NEW\n"
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["config_changes_allowed"] == [".github/a"]


@pytest.mark.parametrize(
    "bad_paths",
    [
        '[".github/zz", ".github/z"]',
        '[".github/z", ".github/z"]',
        '[".github/a\\tb"]',
    ],
)
def test_a4_unsorted_duplicate_and_control_paths_malformed_for_own_and_peer(
    tmp_path: Path, bad_paths: str, capsys
):
    repo = _make_repo(tmp_path)
    _commit(repo)
    (repo / ".github").mkdir()
    (repo / ".github/z").write_text("z\n", encoding="utf-8")
    (repo / ".github/zz").write_text("zz\n", encoding="utf-8")

    own_bad = f'[python]\ndigest = "{TS_DIGEST}"\npaths = {bad_paths}\n'
    (repo / "slop-guard.approval").write_text(own_bad, encoding="utf-8")
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 1
    by_path = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert "cannot be read" in by_path["slop-guard.approval"]["message"]

    peer_bad = f'[ts]\ndigest = "{TS_DIGEST}"\npaths = {bad_paths}\n'
    (repo / "slop-guard.approval").write_text(peer_bad, encoding="utf-8")
    with pytest.raises(ValueError, match=r"UTF-8|control characters"):
        _approve(repo, "main")
    assert (repo / "slop-guard.approval").read_text(encoding="utf-8") == peer_bad


def test_a4_bare_cr_and_unknown_top_level_table_rejected_while_crlf_accepted(
    tmp_path: Path, capsys
):
    repo = _make_repo(tmp_path)
    _commit(repo)
    (repo / ".github").mkdir()
    (repo / ".github/d").write_text("d\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    record = repo / "slop-guard.approval"
    original = record.read_bytes()

    record.write_bytes(original.replace(b"\n", b"\r\n"))
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()
    rc, _, _ = _approve(repo, "main")
    assert rc == 0

    cr_bytes = original.replace(b"\n", b"\r")
    record.write_bytes(cr_bytes)
    assert main(args) == 1
    by_path = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert "cannot be read" in by_path["slop-guard.approval"]["message"]
    with pytest.raises(ValueError, match="Cannot preserve"):
        _approve(repo, "main")
    assert record.read_bytes() == cr_bytes

    extra_bytes = original + b"\n[other]\nvalue = 1\n"
    record.write_bytes(extra_bytes)
    assert main(args) == 1
    by_path = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert "cannot be read" in by_path["slop-guard.approval"]["message"]
    with pytest.raises(ValueError, match="Unknown top-level"):
        _approve(repo, "main")
    assert record.read_bytes() == extra_bytes


def test_a5_atomic_write_preserves_existing_on_failure_and_rejects_directory(
    tmp_path: Path, monkeypatch, capsys
):
    repo = _make_repo(tmp_path)
    _commit(repo)
    record = repo / "slop-guard.approval"
    record.mkdir()
    args = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()

    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("a\n", encoding="utf-8")
    assert main(args) == 1
    by_path = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert "cannot be read" in by_path["slop-guard.approval"]["message"]
    with pytest.raises(ValueError, match="regular file"):
        _approve(repo, "main")
    assert record.is_dir()

    record.rmdir()
    initial_ts = render_approval_record(ts=ApprovalTable(TS_DIGEST, (".github/a",)))
    record.write_text(initial_ts, encoding="utf-8")
    backup = repo / "backup.approval"
    os.link(record, backup)

    real_fdopen = os.fdopen

    class _FailingStream:
        def __init__(self, inner: io.BufferedWriter) -> None:
            self._inner = inner

        def __enter__(self):
            return self

        def __exit__(self, *exc: object) -> None:
            self._inner.close()

        def write(self, data: bytes) -> int:
            self._inner.write(data[:10])
            raise OSError(errno.EFBIG, "File too large")

        def flush(self) -> None:
            self._inner.flush()

    def _failing_fdopen(fd: int, _mode: str = "wb"):
        return _FailingStream(real_fdopen(fd, "wb"))

    monkeypatch.setattr("slop_guard.approval_record.os.fdopen", _failing_fdopen)
    with pytest.raises(OSError, match="File too large"):
        write_approval_record(repo, ApprovalTable(TS_DIGEST, (".github/a",)), engine="python")
    assert record.read_text(encoding="utf-8") == initial_ts
    assert not list(repo.glob(".slop-guard.approval.*.tmp"))

    monkeypatch.undo()
    write_approval_record(repo, ApprovalTable(TS_DIGEST, (".github/a",)), engine="python")
    assert backup.read_text(encoding="utf-8") == initial_ts
    assert "[python]" in record.read_text(encoding="utf-8")
    assert "[ts]" in record.read_text(encoding="utf-8")
