"""Regression suite for audit-hardened Python trust boundaries, ratchet, and JUnit XML."""

import io
import subprocess
from pathlib import Path

import pytest

from slop_guard.approval import ApproveStreams, run_approve
from slop_guard.cli import main
from slop_guard.config import load_config, parse_config_text
from slop_guard.findings import Finding
from slop_guard.gates import evaluate_junit_xml
from slop_guard.git import GitTrustError
from slop_guard.ratchet import diff_findings, evaluate_check
from slop_guard.scan import scan_repository


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


def _init_clean_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        '\n[ts]\nsource_roots = ["web/src"]\n',
        encoding="utf-8",
    )
    (repo / "src/pkg").mkdir(parents=True)
    (repo / "src/pkg/__init__.py").write_text('"""Pkg."""\n', encoding="utf-8")
    (repo / "src/pkg/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: init")
    _git(repo, "checkout", "-b", "feat/probe")
    return repo


def test_root_anchored_excludes_do_not_skip_nested_build_package(tmp_path: Path):
    (tmp_path / "build").mkdir()
    (tmp_path / "build/ignored.py").write_text("X = 1  # ignored top-level build\n")
    (tmp_path / "src/build").mkdir(parents=True)
    (tmp_path / "src/build/module.py").write_text("X = 1  # nested build must be scanned\n")

    findings = scan_repository(tmp_path)
    paths = {(f.rule, f.path) for f in findings}
    assert ("no-hash-comments", "src/build/module.py") in paths
    assert ("no-hash-comments", "build/ignored.py") not in paths


def test_symlinks_embedded_git_and_tracked_gitignored_files_are_blocked(tmp_path: Path):
    repo = _init_clean_git_repo(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    (repo / "src/pkg/link.py").symlink_to(outside)

    outside_cfg = tmp_path / "evil_ruff.toml"
    outside_cfg.write_text("line-length = 999\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs/ruff.toml").symlink_to(outside_cfg)

    nested_git = repo / "vendor_bare"
    (nested_git / "objects").mkdir(parents=True)
    (nested_git / "refs").mkdir(parents=True)
    (nested_git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (nested_git / "config").write_text("[core]\n\tbare = true\n", encoding="utf-8")

    (repo / ".gitignore").write_text("src/pkg/ignored_tracked.py\n", encoding="utf-8")
    (repo / "src/pkg/ignored_tracked.py").write_text("OK = 1\n", encoding="utf-8")
    _git(repo, "add", "-f", "src/pkg/ignored_tracked.py")

    findings = scan_repository(repo)
    rules = {(f.rule, f.path, f.blocking) for f in findings}
    assert ("escaping-symlink", "src/pkg/link.py", True) in rules
    assert ("no-shadow-tool-config", "docs/ruff.toml", True) in rules
    assert ("no-embedded-git-repo", "vendor_bare", True) in rules
    assert ("tracked-gitignored-file", "src/pkg/ignored_tracked.py", True) in rules


def test_polyglot_slop_guard_toml_and_unknown_key_validation(tmp_path: Path):
    repo = _init_clean_git_repo(tmp_path)
    cfg = load_config(repo, base_ref="main")
    assert cfg.source_roots == ("src",)
    assert cfg.policy_sha is not None

    with pytest.raises(ValueError, match="Unknown slop-guard config key"):
        parse_config_text(None, slop_guard_toml_text="[python]\nmax_file_lines = 100\n")


def test_protected_config_diff_and_git_trust_errors(tmp_path: Path, capsys):
    repo = _init_clean_git_repo(tmp_path)
    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\ndisabled_rules = ["no-hash-comments"]\n',
        encoding="utf-8",
    )

    blocked = evaluate_check(repo, base_ref="main", protect_configs=True)
    assert not blocked.ok
    assert any(
        v.rule == "protected-config-modified" and v.path == "slop-guard.toml"
        for v in blocked.violations
    )

    assert (
        run_approve(
            repo,
            "main",
            io=ApproveStreams(
                is_tty=lambda: True,
                prompt=lambda _: "approve",
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
        )
        == 0
    )
    rc_allowed = main(["check", str(repo), "--base", "main", "--protect-configs"])
    assert rc_allowed == 0
    capsys.readouterr()

    with pytest.raises(GitTrustError, match="requires --base"):
        evaluate_check(repo, protect_configs=True)

    rc_bad_ref = main(["check", str(repo), "--base=--invalid-ref"])
    assert rc_bad_ref == 2
    assert "Invalid git ref" in capsys.readouterr().err

    rc_bad_bounds = main(["check", str(repo), "--min-tests", "0"])
    assert rc_bad_bounds == 2
    capsys.readouterr()


def test_base_ref_uses_immutable_tree_for_default_source_roots(tmp_path: Path):
    repo = tmp_path / "flat"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    (repo / "realpkg").mkdir()
    (repo / "realpkg/__init__.py").write_text('"""Real."""\n', encoding="utf-8")
    (repo / "realpkg/app.py").write_text("A = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: base")
    _git(repo, "checkout", "-b", "feat/sneak-src")
    (repo / "src").mkdir()
    (repo / "src/decoy.py").write_text("B = 2\n", encoding="utf-8")

    trusted = load_config(repo, base_ref="main")
    assert trusted.source_roots == ("realpkg",)


def test_ratchet_enforces_one_to_one_metric_ceilings_and_accurate_resolved_count():
    base = [
        Finding(
            rule="max-function-loc",
            path="src/a.py",
            line=1,
            symbol="fn",
            metric_value=80,
            message="base",
        )
    ]
    duplicated_head = [
        Finding(
            rule="max-function-loc",
            path="src/a.py",
            line=1,
            symbol="fn",
            metric_value=75,
            message="first",
        ),
        Finding(
            rule="max-function-loc",
            path="src/a.py",
            line=90,
            symbol="fn",
            metric_value=75,
            message="second",
        ),
    ]
    dup_res = diff_findings(base, duplicated_head)
    assert not dup_res.ok
    assert dup_res.grandfathered_count == 1
    assert len(dup_res.violations) == 1
    assert dup_res.resolved_count == 0

    grown_head = [
        Finding(
            rule="max-function-loc",
            path="src/a.py",
            line=1,
            symbol="fn",
            metric_value=95,
            message="grown",
        )
    ]
    grown_res = diff_findings(base, grown_head)
    assert not grown_res.ok
    assert grown_res.resolved_count == 0


def test_junit_rejects_header_spoof_doctype_status_skip_and_duplicates(tmp_path: Path):
    spoof = tmp_path / "spoof.xml"
    spoof.write_text(
        '<testsuite tests="50" skipped="0" failures="0" errors="0"/>', encoding="utf-8"
    )
    _, spoof_findings = evaluate_junit_xml(spoof, min_tests=1)
    assert {"junit-inconsistent-counts", "junit-test-count-drop"} <= {
        f.rule for f in spoof_findings
    }

    xxe = tmp_path / "xxe.xml"
    xxe.write_text('<!DOCTYPE foo><testsuite tests="0"/>', encoding="utf-8")
    _, xxe_findings = evaluate_junit_xml(xxe, min_tests=1)
    assert xxe_findings[0].rule == "junit-malformed-xml"

    status_skip = tmp_path / "status.xml"
    status_skip.write_text(
        '<testsuite tests="2" skipped="0" failures="0" errors="0">'
        '<testcase classname="a" name="dup" status="skipped"/>'
        '<testcase classname="a" name="dup"><flakyFailure/></testcase>'
        "</testsuite>",
        encoding="utf-8",
    )
    _, status_findings = evaluate_junit_xml(status_skip, min_tests=1)
    rules = {f.rule for f in status_findings}
    assert {"junit-inconsistent-counts", "junit-skipped-tests", "junit-test-failures"} <= rules
