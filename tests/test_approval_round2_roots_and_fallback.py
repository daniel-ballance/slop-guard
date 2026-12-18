"""Regression tests for round-2 amendments A16, A17, A21, A22, and A23 (roots and fallback)."""

import io
import json
import subprocess
import tomllib
from pathlib import Path

from slop_guard.approval import ApproveStreams, run_approve
from slop_guard.approval_record import ApprovalTable, ManifestRow, compute_digest, matches_approval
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


def _make_repo(tmp_path: Path, name: str = "repo", *, policy: str | None = None) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Owner")
    _git(repo, "config", "user.email", "owner@example.com")
    (repo / "src").mkdir()
    (repo / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    if policy is not None:
        (repo / "slop-guard.toml").write_text(policy, encoding="utf-8")
    return repo


def test_a21_matches_approval_requires_w_to_cover_n_and_blocks_flaky_filter(tmp_path: Path, capsys):
    rows = (ManifestRow(".github/b", "-", "100644:" + "1" * 40),)
    digest = compute_digest(rows)
    table = ApprovalTable(digest=digest, paths=(".github/b",))
    assert matches_approval(table, rows, digest, required_paths=frozenset({".github/b"}))
    assert not matches_approval(
        table, rows, digest, required_paths=frozenset({".github/a", ".github/b"})
    )

    repo = _make_repo(tmp_path, policy='[python]\nsource_roots = ["src"]\n')
    (repo / ".github").mkdir()
    (repo / ".gitattributes").write_text(".github/a filter=twice\n", encoding="utf-8")
    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/b").write_text("yes\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0

    (repo / ".github/a").write_text("new\n", encoding="utf-8")
    _commit(repo, "change a")
    _git(
        repo,
        "config",
        "filter.twice.clean",
        'echo run >> runlog; if test "$(wc -l < runlog)" = 4; then printf "old\\n"; else cat; fi',
    )
    assert main(["check", str(repo), "--base", "main", "--protect-configs", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["policy_source"] == "base"
    assert {v["path"] for v in payload["violations"]} == {
        ".github/a",
        ".github/b",
        "slop-guard.approval",
    }


def _assert_identical_without_record(
    repo: Path, args: list[str], saved: str, capsys, *, expected_rc: int
) -> dict[str, object]:
    assert main(args) == expected_rc
    with_rec = capsys.readouterr()
    (repo / "slop-guard.approval").unlink()
    assert main(args) == expected_rc
    without_rec = capsys.readouterr()
    assert with_rec.out == without_rec.out
    assert with_rec.err == without_rec.err
    (repo / "slop-guard.approval").write_text(saved, encoding="utf-8")
    return json.loads(with_rec.out)


def test_a16_a23_deep_nesting_embedded_nul_and_unreadable_w_only_file(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, policy='[python]\nsource_roots = ["src"]\n')
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    deep = "[" * 1300 + "]" * 1300
    (repo / "slop-guard.approval").write_text(f"[python]\npaths={deep}\n", encoding="utf-8")
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    narrow = ["check", str(repo), "--base", "main", "--json"]

    assert main(wide) == 0
    capsys.readouterr()

    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("a\n", encoding="utf-8")
    assert main(wide) == 1
    by_path = {v["path"]: v for v in json.loads(capsys.readouterr().out)["violations"]}
    assert set(by_path) == {".github/a", "slop-guard.approval"}
    assert "cannot be read" in by_path["slop-guard.approval"]["message"]
    assert main(["approve", str(repo), "--base", "main"]) == 2
    capsys.readouterr()

    (repo / "slop-guard.approval").unlink()
    rc, _, _ = _approve(repo, "main")
    assert rc == 0

    saved_valid = (repo / "slop-guard.approval").read_text(encoding="utf-8")
    for broken_policy in (
        f"[python]\nprotected_paths={deep}\n",
        '[python]\nprotected_paths=["x\\u0000z"]\n',
    ):
        (repo / "slop-guard.toml").write_text(broken_policy, encoding="utf-8")
        for args in (wide, narrow):
            data = _assert_identical_without_record(repo, args, saved_valid, capsys, expected_rc=1)
            assert data["policy_source"] == "base"
            violations = data["violations"]
            assert isinstance(violations, list)
            assert "slop-guard.approval" not in {v["path"] for v in violations}

    _git(repo, "checkout", "--", "slop-guard.toml")
    (repo / ".github/a").unlink()
    unreadable = repo / ".github/b"
    unreadable.write_text("secret\n", encoding="utf-8")
    unreadable.chmod(0o000)
    try:
        _assert_identical_without_record(repo, narrow, saved_valid, capsys, expected_rc=0)
    finally:
        unreadable.chmod(0o644)
        unreadable.unlink()


def test_a16_a23_control_char_in_w_only_path_and_w_only_root(tmp_path: Path, capsys):
    repo = _make_repo(tmp_path, policy="[python]\nmax_file_loc = 350\n")
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github/a").write_text("new\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0

    (repo / ".github/b\tt").write_text("x\n", encoding="utf-8")
    narrow = ["check", str(repo), "--base", "main", "--json"]
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]

    rc_with = main(narrow)
    out_with = capsys.readouterr()
    saved = (repo / "slop-guard.approval").read_text(encoding="utf-8")
    (repo / "slop-guard.approval").unlink()
    rc_without = main(narrow)
    out_without = capsys.readouterr()
    assert rc_with == rc_without == 0
    assert out_with.out == out_without.out
    assert out_with.err == out_without.err

    (repo / "slop-guard.approval").write_text(saved, encoding="utf-8")
    assert main(wide) == 2
    assert "control characters" in json.loads(capsys.readouterr().out)["error"]
    assert main(["approve", str(repo), "--base", "main"]) == 2
    assert "control characters" in capsys.readouterr().err

    (repo / ".github/b\tt").unlink()
    (repo / ".github/a").write_text("old\n", encoding="utf-8")
    (repo / "bad\tpkg").mkdir()
    (repo / "bad\tpkg/__init__.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "src/app.py").unlink()
    (repo / "src").rmdir()
    for args in (narrow, wide):
        rc_a = main(args)
        cap_a = capsys.readouterr()
        (repo / "slop-guard.approval").unlink()
        rc_b = main(args)
        cap_b = capsys.readouterr()
        assert rc_a == rc_b
        assert cap_a.out == cap_b.out
        assert cap_a.err == cap_b.err
        (repo / "slop-guard.approval").write_text(saved, encoding="utf-8")
    assert main(["approve", str(repo), "--base", "main"]) == 2
    assert "control characters" in capsys.readouterr().err


def test_a17_first_adoption_and_new_root_after_unrelated_approval(tmp_path: Path, capsys):
    adopt_repo = _make_repo(tmp_path, name="adopt")
    (adopt_repo / "tests").mkdir()
    (adopt_repo / "tests/test_app.py").write_text("assert True\n", encoding="utf-8")
    _commit(adopt_repo)
    _git(adopt_repo, "switch", "-c", "feat")
    (adopt_repo / "slop-guard.toml").write_text("[python]\nmax_file_loc = 350\n", encoding="utf-8")
    rc, out, _ = _approve(adopt_repo, "main")
    assert rc == 0
    assert "new root  src/ (source)" in out
    assert "new root  tests/ (test)" in out
    review_line = next(line for line in out.splitlines() if line.startswith("Review with: "))
    assert review_line.endswith(" -- slop-guard.toml")
    record = tomllib.loads((adopt_repo / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"]["paths"] == ["slop-guard.toml", "src/", "tests/"]
    assert main(["check", str(adopt_repo), "--base", "main", "--protect-configs", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["config_changes_allowed"] == [
        "slop-guard.toml",
        "src/",
        "tests/",
    ]

    repo = _make_repo(tmp_path, name="unrelated", policy="[python]\nmax_file_loc = 350\n")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")
    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("a\n", encoding="utf-8")
    rc_u, _, _ = _approve(repo, "main")
    assert rc_u == 0
    wide = ["check", str(repo), "--base", "main", "--protect-configs", "--json"]
    assert main(wide) == 0
    capsys.readouterr()

    (repo / "tests").mkdir()
    (repo / "tests/test_x.py").write_text("assert True\n", encoding="utf-8")
    assert main(wide) == 1
    mismatch = json.loads(capsys.readouterr().out)
    assert mismatch["policy_source"] == "base"
    assert {v["path"] for v in mismatch["violations"]} == {".github/a", "slop-guard.approval"}


def test_a17_root_only_approval_and_second_new_root_blocks(tmp_path: Path, capsys):
    empty_base = tmp_path / "root-only"
    empty_base.mkdir()
    _git(empty_base, "init", "-b", "main")
    _git(empty_base, "config", "user.name", "Owner")
    _git(empty_base, "config", "user.email", "owner@example.com")
    (empty_base / "slop-guard.toml").write_text("[python]\nmax_file_loc = 350\n", encoding="utf-8")
    _commit(empty_base)
    _git(empty_base, "switch", "-c", "feat")

    (empty_base / "src").mkdir()
    (empty_base / "src/app.py").write_text("X = 1\n", encoding="utf-8")
    narrow_empty = ["check", str(empty_base), "--base", "main", "--json"]
    assert main(narrow_empty) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["rule"] == "missing-src-tree"

    rc_r, out_r, _ = _approve(empty_base, "main")
    assert rc_r == 0
    assert "new root  src/ (source)" in out_r
    assert "Review with:" not in out_r
    assert main(narrow_empty) == 0
    ok_data = json.loads(capsys.readouterr().out)
    assert ok_data["policy_source"] == "head"
    assert ok_data["config_changes_allowed"] == ["src/"]
    assert ok_data["inferred_roots_added"] == ["src"]

    (empty_base / "tools/scripts").mkdir(parents=True)
    (empty_base / "tools/scripts/run.py").write_text("Y = 2\n", encoding="utf-8")
    assert main(narrow_empty) == 1
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["policy_source"] == "base"
    assert blocked["violations"][0]["rule"] == "missing-src-tree"


def test_a22_deleting_inferred_root_after_approval_invalidates_and_can_be_approved(
    tmp_path: Path, capsys
):
    repo = _make_repo(
        tmp_path,
        policy='[python]\nallowed_tool_configs=["slop-guard.toml","g/pyproject.toml"]\n',
    )
    (repo / "g/src").mkdir(parents=True)
    (repo / "g/src/m.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "g/pyproject.toml").write_text('[project]\nname = "g"\n', encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    (repo / ".github").mkdir()
    (repo / ".github/a").write_text("a\n", encoding="utf-8")
    rc, _, _ = _approve(repo, "main")
    assert rc == 0

    _git(repo, "rm", "-r", "g/src")
    _commit(repo, "remove g/src")

    narrow = ["check", str(repo), "--base", "main", "--json"]
    assert main(narrow) == 1
    with_rec = json.loads(capsys.readouterr().out)
    assert with_rec["policy_source"] == "base"
    assert [(v["rule"], v["path"]) for v in with_rec["violations"]] == [
        ("missing-src-tree", "g/src")
    ]

    rc2, out2, _ = _approve(repo, "main")
    assert rc2 == 0
    assert "removed root  g/src/ (source)" in out2
    review_line = next(line for line in out2.splitlines() if line.startswith("Review with: "))
    assert review_line.endswith(" -- .github/a")
    assert main(narrow) == 0
    approved = json.loads(capsys.readouterr().out)
    assert approved["policy_source"] == "head"
    assert approved["config_changes_allowed"] == [".github/a", "g/src/"]


def test_a17_explicit_roots_add_no_root_rows_and_deep_policy_toml_never_crashes(
    tmp_path: Path, capsys
):
    repo = _make_repo(tmp_path, name="explicit")
    (repo / "tests").mkdir()
    (repo / "tests/test_app.py").write_text("assert True\n", encoding="utf-8")
    _commit(repo)
    _git(repo, "switch", "-c", "feat")

    deep = "[" * 1300 + "]" * 1300
    (repo / "slop-guard.toml").write_text(f"[python]\nx={deep}\n", encoding="utf-8")
    assert main(["check", str(repo), "--base", "main", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["path"] == "slop-guard.toml"

    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n', encoding="utf-8"
    )
    rc, out, _ = _approve(repo, "main")
    assert rc == 0
    assert "new root" not in out
    record = tomllib.loads((repo / "slop-guard.approval").read_text(encoding="utf-8"))
    assert record["python"]["paths"] == ["slop-guard.toml"]

    (repo / "pyproject.toml").write_text(f"[tool.slop-guard]\nx={deep}\n", encoding="utf-8")
    for extra in ([], ["--protect-configs"]):
        assert main(["check", str(repo), "--base", "main", *extra, "--json"]) == 1
        data = json.loads(capsys.readouterr().out)
        assert data["policy_source"] == "base"
        assert "pyproject.toml" in {v["path"] for v in data["violations"]}
        assert "slop-guard.approval" not in {v["path"] for v in data["violations"]}
