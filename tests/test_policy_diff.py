"""Tests for semantic policy-weakening detection between a base ref and the working tree."""

import json
import subprocess
from pathlib import Path

from slop_guard.cli import main
from slop_guard.ratchet import evaluate_check
from slop_guard.requirements import GENERATED_TASK_RUNNER


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _init_repo(tmp_path: Path, policy: str) -> Path:
    repo = tmp_path / "repo"
    (repo / "src/domain").mkdir(parents=True)
    (repo / "src/domain/order.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests/test_order.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (repo / "slop-guard.toml").write_text(policy, encoding="utf-8")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    return repo


BASE_POLICY = """
[python]
source_roots = ["src"]
test_roots = ["tests"]
domain_paths = ["src/domain"]
max_file_loc = 300
max_function_loc = 50

[python-verification]
runner = ["pytest"]
min_tests = 10
mutation_score = 0.85

[[python-verification.areas]]
id = "domain"
paths = ["src/domain"]
tests = ["test_ok"]
gates = ["mutation"]
regressions = { test_ok = "expected failure" }
profile_checks = { ios = ["sim_check"] }
"""


def test_tightening_and_additive_policy_changes_report_zero_weakenings(tmp_path: Path):
    repo = _init_repo(tmp_path, BASE_POLICY)
    tighter = BASE_POLICY.replace("max_file_loc = 300", "max_file_loc = 250").replace(
        "min_tests = 10", "min_tests = 12"
    )
    tighter += '\n[[python-verification.areas]]\nid = "extra"\npaths = ["src"]\n'
    (repo / "slop-guard.toml").write_text(tighter, encoding="utf-8")

    res = evaluate_check(repo, base_ref="main")
    assert res.ok
    assert res.policy_weakenings == ()


def test_semantic_policy_weakenings_are_detected_without_blocking(tmp_path: Path, capsys):
    repo = _init_repo(tmp_path, BASE_POLICY)
    weaker = """
[python]
source_roots = ["src"]
test_roots = ["tests"]
domain_paths = []
disabled_rules = ["max-nesting-depth"]
exclude_paths = ["src/legacy"]
max_file_loc = 500
max_function_loc = 80

[python-verification]
runner = ["echo", "ok"]
min_tests = 5
mutation_score = 0.50

[[python-verification.areas]]
id = "domain"
paths = ["src/domain"]
tests = []
gates = []
"""
    (repo / "slop-guard.toml").write_text(weaker, encoding="utf-8")
    (repo / "waivers.toml").write_text(
        '[[waiver]]\nrule = "no-hash-comments"\npath = "src/domain/order.py"\n'
        'reason = "temporary"\nexpires = "2099-01-01"\n',
        encoding="utf-8",
    )

    assert main(["check", str(repo), "--base", "main"]) == 0
    text = capsys.readouterr().out
    assert "Notice  Policy weakened" in text
    assert "max_file_loc raised 300 -> 500" in text
    assert "max_function_loc raised 50 -> 80" in text
    assert "disabled_rules expanded: max-nesting-depth" in text
    assert "domain_paths removed: src/domain" in text
    assert "verification.min_tests lowered 10 -> 5" in text
    assert "verification.mutation_score lowered 0.85 -> 0.5" in text
    assert "verification.runner changed" in text
    assert "verification area 'domain' removed tests: test_ok" in text
    assert "verification area 'domain' removed gates: mutation" in text
    assert "verification area 'domain' changed regression 'test_ok'" in text
    assert "verification area 'domain' removed 'ios' checks: sim_check" in text
    assert "waiver added: no-hash-comments on src/domain/order.py" in text


def test_waiver_extension_and_manifest_removal_are_reported(tmp_path: Path):
    repo = _init_repo(tmp_path, BASE_POLICY)
    (repo / "waivers.toml").write_text(
        '[[waiver]]\nrule = "no-hash-comments"\npath = "src/domain/order.py"\n'
        'reason = "short"\nexpires = "2028-01-01"\n',
        encoding="utf-8",
    )
    (repo / "verification").mkdir()
    manifest = {
        "version": 1,
        "areas": [
            {
                "name": "order",
                "covered_sha256": {},
                "conformance": {
                    "transitions_sha256": "abc",
                    "min_sequences": 4,
                    "negative_fixtures": ["neg-a", "neg-b"],
                },
            }
        ],
    }
    (repo / "verification/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "with waiver and manifest")

    (repo / "waivers.toml").write_text(
        '[[waiver]]\nrule = "no-hash-comments"\npath = "src/domain/order.py"\n'
        'reason = "longer"\nexpires = "2029-06-01"\n',
        encoding="utf-8",
    )
    manifest["areas"][0]["conformance"]["min_sequences"] = 2
    manifest["areas"][0]["conformance"]["negative_fixtures"] = ["neg-a"]
    (repo / "verification/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    res = evaluate_check(repo, base_ref="main")
    assert res.ok
    joined = "\n".join(res.policy_weakenings)
    assert "waiver extended: no-hash-comments" in joined
    assert "conformance area 'order' lowered min_sequences 4 -> 2" in joined
    assert "conformance area 'order' removed negative_fixtures: neg-b" in joined

    (repo / "verification/manifest.json").unlink()
    removed_res = evaluate_check(repo, base_ref="main")
    assert "verification/manifest.json removed" in removed_res.policy_weakenings


def test_removing_policy_entirely_is_reported(tmp_path: Path):
    repo = _init_repo(tmp_path, BASE_POLICY)
    (repo / "slop-guard.toml").unlink()
    res = evaluate_check(repo, base_ref="main")
    assert res.ok
    assert "policy removed (slop-guard.toml)" in res.policy_weakenings


def test_manifest_edge_cases_and_unparseable_base_policy(tmp_path: Path):
    repo = _init_repo(tmp_path, BASE_POLICY)
    (repo / "verification").mkdir()
    manifest = {
        "version": 1,
        "areas": [
            {"name": "plain", "covered_sha256": {}},
            {
                "name": "order",
                "covered_sha256": {},
                "conformance": {"min_sequences": 4, "negative_fixtures": ["neg-a"]},
            },
        ],
    }
    (repo / "verification/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "manifest with two areas")

    (repo / "verification/manifest.json").write_text(
        json.dumps({"version": 1, "areas": [{"name": "plain", "covered_sha256": {}}]}),
        encoding="utf-8",
    )
    removed_area = evaluate_check(repo, base_ref="main")
    assert "conformance manifest removed area 'order'" in removed_area.policy_weakenings

    (repo / "verification/manifest.json").write_text("{", encoding="utf-8")
    bad_json = evaluate_check(repo, base_ref="main")
    assert "verification/manifest.json could not be compared" in bad_json.policy_weakenings

    (repo / "verification/manifest.json").write_text("{}", encoding="utf-8")
    empty_manifest = evaluate_check(repo, base_ref="main")
    assert "conformance manifest removed area 'order'" in empty_manifest.policy_weakenings

    (repo / "slop-guard.toml").write_text("[python]\nunknown_bad_key = 1\n", encoding="utf-8")
    _git(repo, "add", "slop-guard.toml")
    _git(repo, "commit", "-m", "bad base policy")
    (repo / "slop-guard.toml").write_text(BASE_POLICY, encoding="utf-8")
    bad_base = evaluate_check(repo, base_ref="main")
    assert "Could not parse base policy for weakening comparison." in bad_base.policy_weakenings


def test_relocation_and_task_runner_policy_diff_annotations(tmp_path: Path):
    repo = tmp_path / "reloc"
    (repo / "src").mkdir(parents=True)
    (repo / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests/test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text(
        '[tool.slop-guard]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'allowed_tool_configs = ["pyproject.toml"]\n'
        '[tool.slop-guard-verification]\nrunner = ["pytest"]\n',
        encoding="utf-8",
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "legacy")

    (repo / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'allowed_tool_configs = ["pyproject.toml", "slop-guard.toml", "ruff.toml"]\n'
        f"[python-verification]\nrunner = {json.dumps(list(GENERATED_TASK_RUNNER))}\n",
        encoding="utf-8",
    )
    res = evaluate_check(repo, base_ref="main")
    assert res.ok
    assert (
        "allowed_tool_configs expanded: slop-guard.toml (Python policy moved from pyproject.toml)"
        in res.policy_weakenings
    )
    assert "allowed_tool_configs expanded: ruff.toml" in res.policy_weakenings
    assert (
        "verification.runner changed (target: verification/run-guard; review launcher and tasks)"
        in res.policy_weakenings
    )

    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'allowed_tool_configs = ["pyproject.toml", "pkg/slop-guard.toml"]\n'
        '[python-verification]\nrunner = ["uv", "run", "python", "verification/run-guard"]\n',
        encoding="utf-8",
    )
    nested = evaluate_check(repo, base_ref="main")
    assert "allowed_tool_configs expanded: pkg/slop-guard.toml" in nested.policy_weakenings
    assert "verification.runner changed" in nested.policy_weakenings

    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'allowed_tool_configs = ["pyproject.toml"]\n'
        "[python-verification]\nrunner = []\n",
        encoding="utf-8",
    )
    removed = evaluate_check(repo, base_ref="main")
    assert "verification.runner removed" in removed.policy_weakenings

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "already slop-guard")
    (repo / "slop-guard.toml").write_text(
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        'allowed_tool_configs = ["pyproject.toml", "slop-guard.toml"]\n',
        encoding="utf-8",
    )
    same_path = evaluate_check(repo, base_ref="main")
    assert "allowed_tool_configs expanded: slop-guard.toml" in same_path.policy_weakenings
