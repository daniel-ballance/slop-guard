"""Git-based differential ratchet, rename tracking, waiver expiry, and base policy tests."""

import io
import subprocess
from datetime import date
from pathlib import Path

from slop_guard.approval import ApproveStreams, run_approve
from slop_guard.ratchet import evaluate_check


def _approve(repo: Path, base_ref: str = "main") -> None:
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


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_brownfield_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "brownfield"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")

    (repo / "pyproject.toml").write_text(
        '[project]\nname = "legacyapp"\nversion = "0.1.0"\n\n'
        '[tool.slop-guard]\nsource_roots = ["legacyapp"]\ntest_roots = ["tests"]\n'
        "max_file_loc = 20\n",
        encoding="utf-8",
    )
    (repo / "legacyapp").mkdir()
    (repo / "legacyapp/__init__.py").write_text('"""Legacy app."""\n', encoding="utf-8")
    legacy_big = (
        "from typing import Any\n"
        "def legacy_fn(x: Any) -> int:\n"
        "    val = 1  # legacy excuse\n"
        + "".join(f"    step_{i} = {i}\n" for i in range(25))
        + "    return val\n"
    )
    (repo / "legacyapp/monolith.py").write_text(legacy_big, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: initial messy brownfield state")
    _git(repo, "checkout", "-b", "feat/work")
    return repo


def test_brownfield_ratchet_grandfathers_legacy_and_blocks_growth(tmp_path: Path):
    repo = _init_brownfield_git_repo(tmp_path)

    unchanged = evaluate_check(repo, base_ref="main")
    assert unchanged.ok
    assert unchanged.grandfathered_count >= 3

    text = (repo / "legacyapp/monolith.py").read_text(encoding="utf-8")
    shrunk = text.replace("    step_24 = 24\n", "")
    (repo / "legacyapp/monolith.py").write_text(shrunk, encoding="utf-8")
    shrunk_res = evaluate_check(repo, base_ref="main")
    assert shrunk_res.ok

    grown = text + "EXTRA_LINE_1 = 1\nEXTRA_LINE_2 = 2\n"
    (repo / "legacyapp/monolith.py").write_text(grown, encoding="utf-8")
    grown_res = evaluate_check(repo, base_ref="main")
    assert not grown_res.ok
    assert any(v.rule == "max-file-loc" for v in grown_res.violations)


def test_ratchet_blocks_new_violation_even_in_baselined_file_and_tracks_line_moves(tmp_path: Path):
    repo = _init_brownfield_git_repo(tmp_path)

    moved = "\n\n\n" + (repo / "legacyapp/monolith.py").read_text(encoding="utf-8")
    moved = moved.replace("    step_22 = 22\n    step_23 = 23\n    step_24 = 24\n", "")
    (repo / "legacyapp/monolith.py").write_text(moved, encoding="utf-8")
    moved_res = evaluate_check(repo, base_ref="main")
    assert moved_res.ok

    swapped = moved.replace("    val = 1  # legacy excuse\n", "    val = 1  # brand new hack\n")
    (repo / "legacyapp/monolith.py").write_text(swapped, encoding="utf-8")
    swapped_res = evaluate_check(repo, base_ref="main")
    assert not swapped_res.ok
    assert any(v.rule == "no-hash-comments" for v in swapped_res.violations)


def test_ratchet_follows_git_renames_and_never_grandfathers_shadow_configs(tmp_path: Path):
    repo = _init_brownfield_git_repo(tmp_path)

    _git(repo, "mv", "legacyapp/monolith.py", "legacyapp/renamed_monolith.py")
    renamed_res = evaluate_check(repo, base_ref="main")
    assert renamed_res.ok

    (repo / "legacyapp/ruff.toml").write_text("[lint]\nselect = []\n", encoding="utf-8")
    shadow_res = evaluate_check(repo, base_ref="main")
    assert not shadow_res.ok
    assert any(v.rule == "no-shadow-tool-config" and v.blocking for v in shadow_res.violations)


def test_base_ref_ignores_pr_attempt_to_weaken_pyproject_rules(tmp_path: Path):
    repo = _init_brownfield_git_repo(tmp_path)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "legacyapp"\nversion = "0.1.0"\n\n'
        '[tool.slop-guard]\nsource_roots = ["legacyapp"]\n'
        'disabled_rules = ["no-hash-comments", "max-file-loc"]\n',
        encoding="utf-8",
    )
    (repo / "legacyapp/new_slop.py").write_text(
        "X = 1  # agent sneaked this in\n", encoding="utf-8"
    )

    trusted_res = evaluate_check(repo, base_ref="main")
    assert not trusted_res.ok
    assert any(v.rule == "no-hash-comments" for v in trusted_res.violations)
    _approve(repo)
    assert evaluate_check(repo, base_ref="main").ok


def test_waivers_allow_valid_non_expired_and_block_expired(tmp_path: Path):
    repo = _init_brownfield_git_repo(tmp_path)
    (repo / "legacyapp/new_file.py").write_text("X = 1  # temporary\n", encoding="utf-8")
    (repo / "waivers.toml").write_text(
        '[[waiver]]\nrule = "no-hash-comments"\npath = "legacyapp/new_file.py"\n'
        'reason = "approved temporarily"\nexpires = "2027-01-15"\n',
        encoding="utf-8",
    )
    _approve(repo)
    valid_res = evaluate_check(repo, base_ref="main", today=date(2026, 12, 15))
    assert valid_res.ok
    assert valid_res.waived_count == 1

    last_day = evaluate_check(repo, base_ref="main", today=date(2027, 1, 14))
    assert last_day.ok

    for today in (date(2027, 1, 15), date(2027, 2, 1)):
        expired_res = evaluate_check(repo, base_ref="main", today=today)
        assert not expired_res.ok
        assert any(v.rule == "waiver-expired" and v.blocking for v in expired_res.violations)
