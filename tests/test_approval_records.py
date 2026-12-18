"""Tests for content-bound approval records and the interactive `approve` command."""

import io
import json
import shlex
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
    ManifestRow,
    compute_digest,
    compute_manifest,
    render_approval_record,
    write_approval_record,
)
from slop_guard.cli import main

SHARED_VECTOR_DIGEST = "sha256:f7caa699a16ea44ea34bb7006c89248db3e0ac266a06c495b1bcd1a17cbe43b7"
TS_DIGEST = "sha256:" + "a" * 64


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def _commit(repo: Path) -> str:
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "test: snapshot")
    return _git(repo, "rev-parse", "HEAD")


def _approve(repo: Path, base_ref: str = "HEAD", reply: str = "approve") -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    rc = run_approve(
        repo,
        base_ref,
        io=ApproveStreams(
            is_tty=lambda: True,
            prompt=lambda _: reply,
            stdout=stdout,
            stderr=stderr,
        ),
    )
    return rc, stdout.getvalue(), stderr.getvalue()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.name", "Owner")
    _git(tmp_path, "config", "user.email", "owner@example.com")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\n')
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    _commit(tmp_path)
    return tmp_path


def test_shared_digest_test_vector_and_path_validation():
    rows = [
        ManifestRow("z.lock", "120000:257cc5642cb1a054f08cc83f2d943e56fd3ebe99", "-"),
        ManifestRow("a.toml", "-", "100644:3b18e512dba79e4c8300dd08aeb37f8e728b8dad"),
        ManifestRow(
            "dir/b.json",
            "100644:95d09f2b10159347eece71399a7e2e907ea3df4f",
            "100755:e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
        ),
    ]
    assert [row.status for row in rows] == ["deleted", "added", "modified"]
    expected_manifest = (
        "a.toml\t-\t100644:3b18e512dba79e4c8300dd08aeb37f8e728b8dad\n"
        "dir/b.json\t100644:95d09f2b10159347eece71399a7e2e907ea3df4f\t"
        "100755:e69de29bb2d1d6434b8b29ae775ad8c2e48c5391\n"
        "z.lock\t120000:257cc5642cb1a054f08cc83f2d943e56fd3ebe99\t-\n"
    )
    assert compute_manifest(rows) == expected_manifest
    assert compute_digest(rows) == SHARED_VECTOR_DIGEST

    for bad_path in ("a\tb.toml", "a\nb.toml", "a\rb.toml", "a\x7fb.toml", "a\x00b.toml"):
        with pytest.raises(ValueError, match="control characters"):
            compute_manifest(
                [ManifestRow(bad_path, "-", "100644:e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")]
            )


def test_canonical_toml_rendering_and_ts_preservation(tmp_path: Path):
    py_table = ApprovalTable(SHARED_VECTOR_DIGEST, ("a.toml", "dir/b.json", "z.lock"))
    ts_table = ApprovalTable(TS_DIGEST, ("slop-guard.toml",))
    expected = (
        "# Written by `slop-guard approve`. An owner records approval here; do not edit by hand.\n"
        "\n"
        "[python]\n"
        f'digest = "{SHARED_VECTOR_DIGEST}"\n'
        "paths = [\n"
        '    "a.toml",\n'
        '    "dir/b.json",\n'
        '    "z.lock",\n'
        "]\n"
        "\n"
        "[ts]\n"
        f'digest = "{TS_DIGEST}"\n'
        "paths = [\n"
        '    "slop-guard.toml",\n'
        "]\n"
    )
    assert render_approval_record(python=py_table, ts=ts_table) == expected

    record = tmp_path / "slop-guard.approval"
    initial_ts = render_approval_record(ts=ts_table)
    record.write_text(initial_ts, encoding="utf-8")
    write_approval_record(tmp_path, py_table, engine="python")
    assert record.read_text(encoding="utf-8") == expected

    ts_block = expected.split("\n\n[ts]\n", 1)[1]
    updated_py = ApprovalTable("sha256:" + "b" * 64, ('quoted"path.toml',))
    write_approval_record(tmp_path, updated_py, engine="python")
    rewritten = record.read_text(encoding="utf-8")
    assert rewritten.endswith(f"\n\n[ts]\n{ts_block}")
    assert '    "quoted\\"path.toml",' in rewritten


@pytest.mark.parametrize(
    "bad_content",
    [
        "not valid toml [[[",
        'ts = "not-a-table"\n',
        f'[ts]\ndigest = "{TS_DIGEST}"\n',
        f'[ts]\ndigest = "{TS_DIGEST}"\npaths = ["a"]\nextra = 1\n',
        f'[ts]\ndigest = "sha256:{"A" * 64}"\npaths = ["a"]\n',
        f'[ts]\ndigest = "{TS_DIGEST}"\npaths = [123]\n',
        f'[other]\ndigest = "{TS_DIGEST}"\npaths = ["a"]\n',
    ],
)
def test_malformed_ts_table_stops_write_without_modifying_file(repo: Path, bad_content: str):
    record = repo / "slop-guard.approval"
    record.write_text(bad_content, encoding="utf-8")
    (repo / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    with pytest.raises((ValueError, TypeError)):
        _approve(repo)
    assert record.read_text(encoding="utf-8") == bad_content


def test_symlink_approval_record_stops_write(repo: Path):
    target = repo / "other.txt"
    target.write_text("keep\n", encoding="utf-8")
    (repo / "slop-guard.approval").symlink_to(target)
    (repo / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="symlink"):
        _approve(repo)
    assert target.read_text(encoding="utf-8") == "keep\n"


def test_missing_table_and_nested_record_block_with_guidance(repo: Path, capsys):
    (repo / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\nmax_file_loc = 360\n')
    rc, _, _ = _approve(repo)
    assert rc == 0
    saved = (repo / "slop-guard.approval").read_text(encoding="utf-8")
    (repo / "slop-guard.approval").unlink()
    (repo / "src/slop-guard.approval").write_text(saved, encoding="utf-8")

    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 1
    (finding,) = json.loads(capsys.readouterr().out)["violations"]
    assert finding["path"] == "slop-guard.toml"
    assert "slop-guard approve --base" in finding["message"]
    assert "slop-guard.approval" in finding["message"]

    (repo / "slop-guard.approval").write_text(
        render_approval_record(ts=ApprovalTable(TS_DIGEST, ("slop-guard.toml",))),
        encoding="utf-8",
    )
    assert main(["check", str(repo), "--base", "HEAD", "--json"]) == 1
    (finding,) = json.loads(capsys.readouterr().out)["violations"]
    assert finding["path"] == "slop-guard.toml"


@pytest.mark.parametrize(
    "bad_content",
    [
        "not = [valid toml",
        'python = "wrong"\n',
        f'[python]\ndigest = "{TS_DIGEST}"\n',
        f'[python]\ndigest = "{TS_DIGEST}"\npaths = ["uv.lock"]\nextra = true\n',
        '[python]\ndigest = "sha256:short"\npaths = ["uv.lock"]\n',
        f'[python]\ndigest = "sha256:{"F" * 64}"\npaths = ["uv.lock"]\n',
        f'[python]\ndigest = "{TS_DIGEST}"\npaths = "uv.lock"\n',
        f'[python]\ndigest = "{TS_DIGEST}"\npaths = [42]\n',
    ],
)
def test_malformed_record_ignored_when_n_empty_and_blocks_when_n_nonempty(
    repo: Path, bad_content: str, capsys
):
    (repo / "slop-guard.approval").write_text(bad_content, encoding="utf-8")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 0
    capsys.readouterr()

    (repo / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)["violations"]
    by_path = {item["path"]: item for item in findings}
    assert set(by_path) == {"uv.lock", "slop-guard.approval"}
    assert by_path["slop-guard.approval"]["rule"] == "protected-config-modified"
    assert by_path["slop-guard.approval"]["blocking"] is True
    assert "cannot be read" in by_path["slop-guard.approval"]["message"]


def test_symlinked_record_blocks_as_malformed_when_n_nonempty(repo: Path, capsys):
    (repo / "slop-guard.approval").symlink_to(repo / "src/app.py")
    (repo / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    assert main(["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)["violations"]
    assert {item["path"] for item in findings} == {"uv.lock", "slop-guard.approval"}


def test_valid_record_survives_unprotected_edits_and_fails_on_protected_drift_or_revert(
    repo: Path, capsys
):
    (repo / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\nmax_file_loc = 360\n')
    (repo / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    rc, _, _ = _approve(repo)
    assert rc == 0

    args = ["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]
    assert main(args) == 0
    out = capsys.readouterr()
    payload = json.loads(out.out)
    assert payload["policy_source"] == "head"
    assert payload["config_changes_allowed"] == ["slop-guard.toml", "uv.lock"]
    assert "Approved by slop-guard.approval: slop-guard.toml, uv.lock." in out.err

    (repo / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert main(args) == 0
    capsys.readouterr()

    _git(repo, "checkout", "-b", "feature")
    _commit(repo)
    _git(repo, "checkout", "main")
    (repo / "README.txt").write_text("unrelated main edit\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "checkout", "feature")
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    capsys.readouterr()
    _git(repo, "checkout", "main")
    _git(repo, "reset", "--hard", "HEAD~1")
    (repo / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\nmax_file_loc = 360\n')
    (repo / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    rc, _, _ = _approve(repo)
    assert rc == 0

    (repo / "uv.lock").write_text("version = 3\n", encoding="utf-8")
    _, _, _, expected_digest = collect_protected_diff(repo, "HEAD")
    assert main(args) == 1
    findings = json.loads(capsys.readouterr().out)["violations"]
    by_path = {item["path"]: item for item in findings}
    assert set(by_path) == {"slop-guard.toml", "uv.lock", "slop-guard.approval"}
    record_msg = by_path["slop-guard.approval"]["message"]
    assert "records approval of a different set of changes" in record_msg
    assert "slop-guard approve" in record_msg
    assert expected_digest not in record_msg

    rc, _, _ = _approve(repo)
    assert rc == 0
    assert main(args) == 0
    capsys.readouterr()

    (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    assert main(args) == 1
    findings = json.loads(capsys.readouterr().out)["violations"]
    assert {item["path"] for item in findings} == {"slop-guard.toml", "slop-guard.approval"}


def test_record_file_is_never_protected_or_reported(repo: Path, capsys):
    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\nprotected_paths = ["slop-guard.approval"]\n'
    )
    _commit(repo)

    record = repo / "slop-guard.approval"
    record.write_text(
        render_approval_record(python=ApprovalTable(TS_DIGEST, ("uv.lock",))),
        encoding="utf-8",
    )
    args = ["check", str(repo), "--base", "HEAD", "--protect-configs", "--json"]
    assert main(args) == 0
    capsys.readouterr()

    _commit(repo)
    record.unlink()
    assert main(args) == 0
    capsys.readouterr()

    (repo / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    rc, _, _ = _approve(repo)
    assert rc == 0
    assert "slop-guard.approval" not in record.read_text(encoding="utf-8").split("\n\n", 1)[1]
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["config_changes_allowed"] == ["uv.lock"]


def test_approve_command_exits_and_interactive_flow(repo: Path):
    out_empty, err_empty = io.StringIO(), io.StringIO()
    rc_empty = run_approve(
        repo,
        "HEAD",
        io=ApproveStreams(is_tty=lambda: False, stdout=out_empty, stderr=err_empty),
    )
    assert rc_empty == 0
    assert out_empty.getvalue() == "No protected changes to approve.\n"
    assert not (repo / "slop-guard.approval").exists()

    (repo / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\nmax_file_loc = 360\n')
    (repo / "uv.lock").unlink()

    out_notty, err_notty = io.StringIO(), io.StringIO()
    rc_notty = run_approve(
        repo,
        "HEAD",
        io=ApproveStreams(is_tty=lambda: False, stdout=out_notty, stderr=err_notty),
    )
    assert rc_notty == 2
    assert "added" in out_notty.getvalue()
    assert "conftest.py" in out_notty.getvalue()
    assert "modified" in out_notty.getvalue()
    assert "slop-guard.toml" in out_notty.getvalue()
    assert "deleted" in out_notty.getvalue()
    assert "uv.lock" in out_notty.getvalue()
    expected_cmd = (
        f"Review with: git --literal-pathspecs -C {shlex.quote(str(repo.resolve()))} "
        "diff --no-relative --ignore-submodules=none HEAD -- "
        "conftest.py slop-guard.toml uv.lock"
    )
    assert expected_cmd in out_notty.getvalue()
    assert "Read any untracked files directly. Git diff omits them." in out_notty.getvalue()
    assert "interactive terminal" in err_notty.getvalue()
    assert not (repo / "slop-guard.approval").exists()

    for bad_reply in ("", "yes", "APPROVE", "approve please"):
        rc_bad, out_bad, _ = _approve(repo, "HEAD", reply=bad_reply)
        assert rc_bad == 1
        assert "Not approved." in out_bad
        assert not (repo / "slop-guard.approval").exists()

    def _eof(_prompt: str) -> str:
        raise EOFError

    out_eof = io.StringIO()
    assert (
        run_approve(
            repo,
            "HEAD",
            io=ApproveStreams(
                is_tty=lambda: True, prompt=_eof, stdout=out_eof, stderr=io.StringIO()
            ),
        )
        == 1
    )
    assert "Not approved." in out_eof.getvalue()
    assert not (repo / "slop-guard.approval").exists()

    seen_prompts: list[str] = []

    def _accept(prompt_text: str) -> str:
        seen_prompts.append(prompt_text)
        return "  approve  "

    out_ok = io.StringIO()
    rc_ok = run_approve(
        repo,
        "HEAD",
        io=ApproveStreams(is_tty=lambda: True, prompt=_accept, stdout=out_ok, stderr=io.StringIO()),
    )
    assert rc_ok == 0
    assert seen_prompts == ['Type "approve" to record approval of these 3 path(s): ']
    assert (repo / "slop-guard.approval").is_file()
    assert "Commit slop-guard.approval" in out_ok.getvalue()


def test_approve_cli_requires_base_and_handles_symlink_and_mode_blobs(repo: Path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["approve", str(repo)])
    assert exc.value.code == 2
    capsys.readouterr()

    (repo / "uv.lock").chmod(0o755)
    _, _, rows, _ = collect_protected_diff(repo, "HEAD")
    assert len(rows) == 1
    assert rows[0].path == "uv.lock"
    assert rows[0].status == "modified"
    assert rows[0].base.startswith("100644:")
    assert rows[0].head.startswith("100755:")
    assert main(["approve", str(repo), "--base", "HEAD"]) == 2
    assert "interactive terminal" in capsys.readouterr().err
    assert not (repo / "slop-guard.approval").exists()

    (repo / "uv.lock").unlink()
    (repo / "uv.lock").symlink_to("missing-target")
    head_entry = git_worktree_entry(repo, "uv.lock")
    assert head_entry.startswith("120000:")
    _commit(repo)
    assert git_entry_at_commit(repo, "HEAD", "uv.lock") == head_entry

    (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
    _commit(repo)
    (repo / ".gitignore").unlink()
    (repo / ".gitignore").mkdir()
    assert git_worktree_entry(repo, ".gitignore") == "-"


def test_explain_and_help_describe_approval_record(capsys):
    assert main(["explain", "protected-config-modified", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert "slop-guard approve --base" in doc["fix"]
    assert "slop-guard.approval" in doc["fix"]
    assert "--allow-config-changes" not in doc["fix"]

    with pytest.raises(SystemExit) as check_help:
        main(["check", "--help"])
    assert check_help.value.code == 0
    check_text = capsys.readouterr().out
    assert "--allow-config-changes" not in check_text
    assert "slop-guard.approval" in check_text
    assert "terminal" in check_text

    with pytest.raises(SystemExit) as approve_help:
        main(["approve", "--help"])
    assert approve_help.value.code == 0
    help_text = capsys.readouterr().out
    assert "--base" in help_text
    assert "approve" in help_text
    assert "slop-guard.approval" in help_text
    assert "terminal" in help_text
