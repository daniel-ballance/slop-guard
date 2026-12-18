"""Regression tests for round-3 review fixes and amendments A25 through A29."""

import hashlib
import io
import json
import subprocess
import sys
import tomllib
from pathlib import Path

from slop_guard.approval import ApproveStreams, collect_protected_diff, run_approve
from slop_guard.approval_record import ManifestRow, compute_digest, compute_manifest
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


def _make_tool_repo(tmp_path: Path, name: str = "tool") -> Path:
    tool = tmp_path / name
    tool.mkdir()
    _git(tool, "init", "-b", "main")
    _git(tool, "config", "user.name", "Owner")
    _git(tool, "config", "user.email", "owner@example.com")
    (tool / "tests").mkdir()
    (tool / "tests/test_x.py").write_text("assert True\n", encoding="utf-8")
    (tool / "src").mkdir()
    (tool / "src/m.py").write_text("M = 1\n", encoding="utf-8")
    (tool / "f").write_text("1\n", encoding="utf-8")
    _commit(tool, "v1")
    return tool


def _run_cli_subprocess(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "slop_guard.cli", *args],
        capture_output=True,
        check=False,
    )


def test_a27_manifest_row_kinds_and_fixed_new_tests_root_digest(tmp_path: Path, capsys):
    new_src = ManifestRow("src/", "-", "source")
    new_test = ManifestRow("tests/", "-", "test")
    new_both = ManifestRow("pkg/", "-", "source+test")
    rem_src = ManifestRow("old/", "source", "-")
    chg_root = ManifestRow("packages/tests/", "test", "source+test")
    file_mod = ManifestRow(".github/a", "100644:" + "1" * 40, "100644:" + "2" * 40)

    assert all(row.is_root for row in (new_src, new_test, new_both, rem_src, chg_root))
    assert not file_mod.is_root
    assert (new_src.status, new_src.display_target) == ("new root", "src/ (source)")
    assert (new_test.status, new_test.display_target) == ("new root", "tests/ (test)")
    assert (new_both.status, new_both.display_target) == ("new root", "pkg/ (source+test)")
    assert (rem_src.status, rem_src.display_target) == ("removed root", "old/ (source)")
    assert (chg_root.status, chg_root.display_target) == (
        "changed root",
        "packages/tests/ (test -> source+test)",
    )
    assert (file_mod.status, file_mod.display_target) == ("modified", ".github/a")

    repo = _make_repo(tmp_path, policy="[python]\n")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")
    (repo / "tests").mkdir()
    (repo / "tests/test_a.py").write_text("assert True\n", encoding="utf-8")

    _, _, rows, digest = collect_protected_diff(repo, "main")
    assert rows == (ManifestRow("tests/", "-", "test"),)
    expected_manifest = "tests/\t-\ttest\n"
    expected_digest = f"sha256:{hashlib.sha256(expected_manifest.encode('utf-8')).hexdigest()}"
    assert compute_manifest(rows) == expected_manifest
    assert digest == compute_digest(rows) == expected_digest

    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert "  new root  tests/ (test)\n" in out
    assert "Review with:" not in out
    assert "untracked files" not in out
    record = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"] == {"digest": expected_digest, "paths": ["tests/"]}

    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 0
    out_check = capsys.readouterr()
    payload = json.loads(out_check.out)
    assert payload["policy_source"] == "head"
    assert payload["config_changes_allowed"] == ["tests/"]
    assert "Approved by slop-guard.approval: tests/." in out_check.err


def test_a27_existing_test_root_gaining_source_kind_invalidates_and_lists_changed_root(
    tmp_path: Path, capsys
):
    repo = _make_repo(tmp_path, policy="[python]\n")
    (repo / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n', encoding="utf-8"
    )
    (repo / "packages/tests/tests").mkdir(parents=True)
    (repo / "packages/tests/pyproject.toml").write_text('[project]\nname = "tests"\n')
    (repo / "packages/tests/tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    (repo / ".github").mkdir()
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/a").write_text("x", encoding="utf-8")
    rc1, out1, _ = _approve(repo, "main")
    assert rc1 == 0
    assert "packages/tests/" not in out1
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(wide) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["policy_source"] == "head"
    assert first["config_changes_allowed"] == [".github/a"]
    assert first["inferred_roots_added"] == []

    (repo / "packages/tests/app.py").write_text("X = 1\n", encoding="utf-8")
    assert main(wide) == 1
    mismatch = json.loads(capsys.readouterr().out)
    assert mismatch["policy_source"] == "base"
    assert {v["path"] for v in mismatch["violations"]} == {".github/a", "slop-guard.approval"}

    _, _, rows2, _ = collect_protected_diff(repo, "main")
    assert ManifestRow("packages/tests/", "test", "source+test") in rows2
    rc2, out2, _ = _approve(repo, "main")
    assert rc2 == 0
    assert "  changed root  packages/tests/ (test -> source+test)\n" in out2
    review_line = next(line for line in out2.splitlines() if line.startswith("Review with: "))
    assert review_line.endswith(" -- .github/a")
    record = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"]["paths"] == [".github/a", "packages/tests/"]

    assert main(wide) == 0
    second_cap = capsys.readouterr()
    second = json.loads(second_cap.out)
    assert second["policy_source"] == "head"
    assert second["config_changes_allowed"] == [".github/a", "packages/tests/"]
    assert second["inferred_roots_added"] == ["packages/tests"]
    assert "Approved by slop-guard.approval: .github/a, packages/tests/." in second_cap.err


def test_a27_newly_approved_test_root_gaining_source_kind_invalidates_record(
    tmp_path: Path, capsys
):
    repo = _make_repo(tmp_path, policy="[python]\n")
    (repo / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n', encoding="utf-8"
    )
    (repo / "packages/tests").mkdir(parents=True)
    (repo / "packages/tests/pyproject.toml").write_text('[project]\nname = "tests"\n')
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / "packages/tests/tests").mkdir()
    (repo / "packages/tests/tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    rc1, out1, _ = _approve(repo, "main")
    assert rc1 == 0
    assert "  new root  packages/tests/ (test)\n" in out1
    assert "  new root  packages/tests/tests/ (test)\n" in out1
    digest1 = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))["python"][
        "digest"
    ]
    _commit(repo, "approve test root")

    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(wide) == 0
    ok1 = json.loads(capsys.readouterr().out)
    assert ok1["policy_source"] == "head"
    assert ok1["inferred_roots_added"] == []

    (repo / "packages/tests/app.py").write_text("X = 1\n", encoding="utf-8")
    _commit(repo, "add source module in test root")
    assert main(wide) == 0
    fallback = json.loads(capsys.readouterr().out)
    assert fallback["policy_source"] == "base"
    assert fallback["config_changes_allowed"] == []

    rc2, out2, _ = _approve(repo, "main")
    assert rc2 == 0
    assert "  new root  packages/tests/ (source+test)\n" in out2
    assert "  new root  packages/tests/tests/ (test)\n" in out2
    digest2 = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))["python"][
        "digest"
    ]
    assert digest2 != digest1
    assert main(wide) == 0
    ok2 = json.loads(capsys.readouterr().out)
    assert ok2["policy_source"] == "head"
    assert ok2["config_changes_allowed"] == ["packages/tests/", "packages/tests/tests/"]
    assert ok2["inferred_roots_added"] == ["packages/tests"]


def test_a25_populated_submodule_and_tests_gitlink_keep_digest_identical(tmp_path: Path, capsys):
    tool = _make_tool_repo(tmp_path)
    repo = _make_repo(tmp_path, name="super", policy="[python]\n")
    (repo / ".github").mkdir()
    _git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(tool), "vendor")
    _git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(tool), "tests")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    _git(repo, "submodule", "deinit", "-f", "vendor")
    _git(repo, "submodule", "deinit", "-f", "tests")
    (repo / ".github/a").write_text("x", encoding="utf-8")

    _, _, rows_absent, digest_absent = collect_protected_diff(repo, "main")
    assert [r.path for r in rows_absent] == [".github/a"]
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(wide) == 0
    assert json.loads(capsys.readouterr().out)["policy_source"] == "head"

    _git(repo, "-c", "protocol.file.allow=always", "submodule", "update", "--init", "vendor")
    _git(repo, "-c", "protocol.file.allow=always", "submodule", "update", "--init", "tests")
    _, _, rows_pop, digest_pop = collect_protected_diff(repo, "main")
    assert rows_pop == rows_absent
    assert digest_pop == digest_absent
    assert main(wide) == 1
    pop_payload = json.loads(capsys.readouterr().out)
    assert pop_payload["policy_source"] == "head"
    assert pop_payload["config_changes_allowed"] == [".github/a"]
    assert {v["rule"] for v in pop_payload["violations"]} == {"no-embedded-git-repo"}

    _git(repo, "submodule", "deinit", "-f", "vendor")
    _git(repo, "submodule", "deinit", "-f", "tests")
    _, _, rows_again, digest_again = collect_protected_diff(repo, "main")
    assert rows_again == rows_absent
    assert digest_again == digest_absent
    assert main(wide) == 0
    again_payload = json.loads(capsys.readouterr().out)
    assert again_payload["policy_source"] == "head"
    assert again_payload["config_changes_allowed"] == [".github/a"]


def test_a25_base_inferred_root_under_submodule_is_not_retained(tmp_path: Path):
    tool = _make_tool_repo(tmp_path)
    repo = _make_repo(tmp_path, name="replace-root", policy="[python]\n")
    (repo / "pkg/src").mkdir(parents=True)
    (repo / "pkg/pyproject.toml").write_text('[project]\nname = "pkg"\n', encoding="utf-8")
    (repo / "pkg/src/m.py").write_text("M = 1\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    _git(repo, "rm", "-rf", "pkg")
    _git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(tool), "pkg")
    _, _, rows_pop, digest_pop = collect_protected_diff(repo, "main")
    assert ManifestRow("pkg/src/", "source", "-") in rows_pop

    _git(repo, "submodule", "deinit", "-f", "pkg")
    _, _, rows_absent, digest_absent = collect_protected_diff(repo, "main")
    assert rows_absent == rows_pop
    assert digest_absent == digest_pop


def test_a28_failed_w_with_empty_n_emits_no_git_warnings_to_stderr(tmp_path: Path):
    repo1 = _make_repo(tmp_path, name="unreadable-ignore", policy="[python]\n")
    (repo1 / ".github").mkdir()
    _commit(repo1)
    _git(repo1, "switch", "-c", "feat")
    (repo1 / ".github/a").write_text("x", encoding="utf-8")
    rc, _, _ = _approve(repo1, "main")
    assert rc == 0
    (repo1 / ".github/a").unlink()
    ignore1 = repo1 / ".gitignore"
    ignore1.write_text("", encoding="utf-8")
    ignore1.chmod(0o000)
    try:
        with_rec = _run_cli_subprocess("check", str(repo1), "--base", "main", "--json")
        (repo1 / "slop-guard.approval").unlink()
        without_rec = _run_cli_subprocess("check", str(repo1), "--base", "main", "--json")
        assert with_rec.returncode == without_rec.returncode == 0
        assert with_rec.stdout == without_rec.stdout
        assert with_rec.stderr == without_rec.stderr == b""
    finally:
        ignore1.chmod(0o644)

    repo2 = _make_repo(tmp_path, name="dangling-ignore", policy="[python]\n")
    (repo2 / ".github").mkdir()
    (repo2 / ".gitignore").symlink_to("absent")
    _commit(repo2)
    _git(repo2, "switch", "-c", "feat")
    (repo2 / ".github/a").write_text("x", encoding="utf-8")
    rc2, _, _ = _approve(repo2, "main")
    assert rc2 == 0
    (repo2 / ".github/a").unlink()
    (repo2 / "bad\tpkg/tests").mkdir(parents=True)
    (repo2 / "bad\tpkg/tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    saved = (repo2 / "slop-guard.approval").read_text(encoding="utf-8")
    for extra in ((), ("--protect-configs",)):
        with_rec = _run_cli_subprocess("check", str(repo2), "--base", "main", *extra, "--json")
        (repo2 / "slop-guard.approval").unlink()
        without_rec = _run_cli_subprocess("check", str(repo2), "--base", "main", *extra, "--json")
        assert with_rec.returncode == without_rec.returncode == 1
        assert with_rec.stdout == without_rec.stdout
        assert with_rec.stderr == without_rec.stderr == b""
        (repo2 / "slop-guard.approval").write_text(saved, encoding="utf-8")


def test_a28_diff_order_file_missing_or_present_does_not_affect_selection(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, policy="[python]\n")
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    (repo / "order").write_text(".github/*\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/a").write_text("new\n", encoding="utf-8")
    _git(repo, "config", "diff.orderFile", "order")
    rc1, _, _ = _approve(repo, "main")
    assert rc1 == 0
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(wide) == 0
    assert json.loads(capsys.readouterr().out)["policy_source"] == "head"

    (repo / "order").unlink()
    assert main(wide) == 0
    after = json.loads(capsys.readouterr().out)
    assert after["policy_source"] == "head"
    assert after["config_changes_allowed"] == [".github/a"]
    rc2, _, _ = _approve(repo, "main")
    assert rc2 == 0


def test_a26_no_policy_on_either_side_uses_base_inferred_roots(tmp_path: Path):
    repo = _make_repo(tmp_path, name="no-policy", policy=None)
    (repo / "tests").mkdir()
    (repo / "tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    rc0, out0, _ = _approve(repo, "main")
    assert rc0 == 0
    assert out0 == "No protected changes to approve.\n"
    assert not (repo / "slop-guard.approval").exists()

    (repo / "extra/tests").mkdir(parents=True)
    (repo / "extra/tests/test_b.py").write_text("assert True\n", encoding="utf-8")
    _, _, rows_extra, _ = collect_protected_diff(repo, "main")
    assert rows_extra == (ManifestRow("extra/tests/", "-", "test"),)

    ts_only = _make_repo(tmp_path, name="ts-only", policy="[ts]\n")
    (ts_only / "tests").mkdir()
    (ts_only / "tests/test_a.py").write_text("assert True\n", encoding="utf-8")
    _commit(ts_only)
    _git(ts_only, "switch", "-c", "feat")
    rc_ts, out_ts, _ = _approve(ts_only, "main")
    assert rc_ts == 0
    assert out_ts == "No protected changes to approve.\n"

    (ts_only / "slop-guard.toml").write_text("[python]\n[ts]\n", encoding="utf-8")
    _, _, rows_adopt, _ = collect_protected_diff(ts_only, "main")
    assert [row.path for row in rows_adopt] == ["slop-guard.toml", "src/", "tests/"]
    assert ManifestRow("src/", "-", "source") in rows_adopt
    assert ManifestRow("tests/", "-", "test") in rows_adopt


def test_a29_unmerged_regular_file_and_symlink_index_rules(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, policy='[python]\nsource_roots = ["src"]\n')
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/a").write_text("new\n", encoding="utf-8")
    blob_a = _git(repo, "rev-parse", "main:.github/a")
    _git(repo, "rm", "--cached", "-f", ".github/a")
    conflict_a = "".join(f"100644 {blob_a} {stage}\t.github/a\n" for stage in (1, 2, 3))
    subprocess.run(
        ["git", "update-index", "--index-info"],
        cwd=repo,
        input=conflict_a,
        text=True,
        check=True,
    )

    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(wide) == 0
    assert json.loads(capsys.readouterr().out)["policy_source"] == "head"

    _git(repo, "config", "core.fileMode", "false")
    assert main(wide) == 2
    assert "Unmerged index entry" in json.loads(capsys.readouterr().out)["error"]
    assert main(["approve", str(repo), "--base", "main"]) == 2
    assert "Unmerged index entry" in capsys.readouterr().err

    _git(repo, "add", ".github/a")
    (repo / ".github/sym").symlink_to("target-v2")
    conflict_sym = "".join(f"120000 {blob_a} {stage}\t.github/sym\n" for stage in (1, 2, 3))
    subprocess.run(
        ["git", "update-index", "--index-info"],
        cwd=repo,
        input=conflict_sym,
        text=True,
        check=True,
    )
    _, _, rows_sym, _ = collect_protected_diff(repo, "main")
    by_path = {row.path: row for row in rows_sym}
    assert by_path[".github/sym"].head.startswith("120000:")


def test_a25_failed_w_nonempty_n_matches_no_record_while_malformed_and_mismatch_add_finding(
    tmp_path: Path, capsys
):
    repo = _make_repo(tmp_path, policy="[python]\nmax_file_loc = 350\n")
    (repo / ".github").mkdir()
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/a").write_text("v1\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0
    saved = (repo / "slop-guard.approval").read_text(encoding="utf-8")

    (repo / "slop-guard.toml").write_text("not = [valid toml\n", encoding="utf-8")
    for extra in ((), ("--protect-configs",)):
        with_rec = _run_cli_subprocess("check", str(repo), "--base", "main", *extra, "--json")
        (repo / "slop-guard.approval").unlink()
        without_rec = _run_cli_subprocess("check", str(repo), "--base", "main", *extra, "--json")
        assert with_rec.returncode == without_rec.returncode == 1
        assert with_rec.stdout == without_rec.stdout
        assert with_rec.stderr == without_rec.stderr == b""
        payload = json.loads(with_rec.stdout.decode("utf-8"))
        assert "slop-guard.approval" not in {v["path"] for v in payload["violations"]}
        (repo / "slop-guard.approval").write_text(saved, encoding="utf-8")

    (repo / "slop-guard.toml").write_text("[python]\nmax_file_loc = 300\n", encoding="utf-8")
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 1
    mismatch = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert (
        "records approval of a different set of changes"
        in mismatch["slop-guard.approval"]["message"]
    )

    (repo / "slop-guard.approval").write_text("[python]\nbad = true\n", encoding="utf-8")
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 1
    malformed = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert "cannot be read" in malformed["slop-guard.approval"]["message"]
