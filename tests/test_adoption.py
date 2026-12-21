"""Exercise the public workflow with repositories independent from the scanner."""

import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from slop_guard.adoption import setup
from slop_guard.adoption.adapter import run_checks
from slop_guard.adoption.assessment import CATALOG, PHASES, assess
from slop_guard.adoption.cli import main
from slop_guard.adoption.inventory import POLICY, SCOPE, WORKFLOW, inspect_project
from slop_guard.adoption.setup import Changes, apply

PIN = "f" * 40


def _git(root: Path, *args: str):
    return subprocess.run(
        ["git", "-c", "user.name=Demo", "-c", "user.email=demo@example.org", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _call(capsys, root, command, *args, expected=0):
    code = main([command, str(root), *args, "--json"])
    result = json.loads(capsys.readouterr().out)
    assert code == expected, result
    assert result["schema_version"] == 1
    assert result["ok"] is (expected == 0)
    return result


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src/prices.py").write_text("PRICE = 1\n")
    _git(root, "init", "-b", "main")
    _git(root, "add", "src")
    _git(root, "commit", "-m", "Initial")
    return root


def _states(result):
    return {row["id"]: row["state"] for row in result["capabilities"]}


def test_catalog_is_ordered_and_covers_every_layer_and_stage():
    known = set()
    for item in CATALOG:
        assert item.id not in known
        assert set(item.needs) <= known
        assert all((item.owner, item.negative, item.verify, item.action))
        assert set(item.tiers) <= {1, 2, 3}
        assert item.packages
        known.add(item.id)
    assert {item.phase for item in CATALOG} == set(range(len(PHASES))) == set(range(10))
    assert {item.layer for item in CATALOG} == {
        "1",
        "2",
        "3a",
        "3b",
        "3c",
        "3d",
        "3e",
        "3f",
        "4",
        "5",
        "integrity",
    }


def test_assessment_discovers_without_running_code(tmp_path, capsys):
    root = _project(tmp_path)
    (root / "pyproject.toml").write_text(
        '[project]\nname="demo"\ndependencies=["FastAPI", "psycopg[binary]"]\n'
        '[project.scripts]\napp="prices:app"\n[build-system]\nrequires=[]\n'
        '[dependency-groups]\ndev = ["pytest", "hypothesis>=6", "ruff"]\n'
        '[tool.slop-guard]\nsource_roots=["src"]\n'
        '[tool.slop-guard-verification]\nrunner=["touch","unexpected"]\n'
    )
    result = _call(capsys, root, "assess", "--base", "main", "--package", "operations")
    assert result["layout"]["python"]["source_roots"] == ["src"]
    assert {"python", "api", "database", "cli", "operations", "library"} <= set(result["packages"])
    assert _states(result)["properties"] == "detected"
    assert _states(result)["junit"] == "configured"
    assert _states(result)["rollout"] == "unknown"
    assert not (root / "unexpected").exists()
    assert _call(capsys, root, "adopt")["actions"] == []
    assert not (root / POLICY).exists()
    assert main(["assess", str(root)]) == 0
    assert "sources ['src']" in capsys.readouterr().out


def test_dry_run_apply_upgrade_and_customizations(tmp_path, capsys, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_PIN", PIN)
    args = ["--owner", "@demo/owners", "--profile", "integrity", "--agents", "--base", "main"]
    preview = _call(capsys, root, "adopt", *args, "--plan")
    assert _git(root, "status", "--porcelain").stdout == b""
    assert main(["adopt", str(root), *args, "--plan"]) == 0
    assert "create  slop-guard.toml" in capsys.readouterr().out
    _call(capsys, root, "adopt", *args)
    for edit in preview["actions"]:
        assert (root / edit["path"]).read_text() == edit["content"]
    policy = tomllib.loads((root / POLICY).read_text())
    assert "max-file-loc" in policy["python"]["disabled_rules"]
    assert PIN in (root / WORKFLOW).read_text()
    assert "execute-python" not in (root / WORKFLOW).read_text()
    assert "@demo/owners" in (root / ".github/CODEOWNERS").read_text()
    assert "--base main" in (root / "AGENTS.md").read_text()
    (root / "AGENTS.md").write_text("Existing instructions")
    assert _call(capsys, root, "adopt", *args)["actions"] == []
    assert (root / "AGENTS.md").read_text() == "Existing instructions"
    monkeypatch.setenv("SLOP_GUARD_PIN", "a" * 40)
    assert _call(capsys, root, "adopt", *args)["actions"] == []
    assert _call(capsys, root, "upgrade")["actions"] == [{"path": WORKFLOW, "kind": "update"}]
    assert "a" * 40 in (root / WORKFLOW).read_text()
    (root / WORKFLOW).write_text("custom")
    (root / ".github/CODEOWNERS").write_text("* @owner")
    assert _call(capsys, root, "upgrade", *args)["actions"] == []
    assert (root / WORKFLOW).read_text() == "custom"
    assert (root / ".github/CODEOWNERS").read_text() == "* @owner"


def test_brownfield_ratchet_and_failures(tmp_path, capsys, monkeypatch):
    root = _project(tmp_path)
    source = root / "src/prices.py"
    source.write_text("# old\nPRICE = 1\n")
    _git(root, "commit", "-am", "Legacy")
    _call(capsys, root, "adopt")
    checked = _call(capsys, root, "check", "--base", "main")
    assert checked["reports"]["python"]["grandfathered_count"] == 1
    source.write_text("# old\n# new\nPRICE = 1\n")
    assert main(["check", str(root), "--base", "main"]) == 1
    assert "src/prices.py" in capsys.readouterr().out
    assert main(["assess", str(root), "--base", "absent"]) == 2
    assert "resolve" in capsys.readouterr().out
    assert _call(capsys, root, "assess")["reports"]["python"]["ok"] is False
    monkeypatch.delenv("SLOP_GUARD_PIN", raising=False)
    _call(capsys, root, "adopt", "--github", expected=2)
    monkeypatch.setenv("SLOP_GUARD_PIN", PIN)
    _call(capsys, root, "adopt", "--owner", "@bad\n/path", expected=2)
    assert not (root / WORKFLOW).exists()


def test_new_starter_and_validation(tmp_path, capsys, monkeypatch):
    root = tmp_path / "api"
    monkeypatch.setenv("SLOP_GUARD_PIN", PIN)
    flags = ["--python", "--api", "--postgres", "--github"]
    _call(capsys, root, "new", *flags, "--plan")
    assert not root.exists()
    _call(capsys, root, "new", *flags)
    assert (
        "psycopg[binary]"
        in tomllib.loads((root / "pyproject.toml").read_text())["project"]["dependencies"]
    )
    checked = _call(capsys, root, "check")
    assert checked["reports"]["python"]["ok"]
    assert inspect_project(root).verification["python"].runner[:3] == ("uv", "run", "--locked")
    workflow = (root / WORKFLOW).read_text()
    assert "execute-python" in workflow
    assert "needs: [static, execute-python]" in workflow
    assert "evidence candidate" in workflow
    assert "verify candidate" in workflow
    assert (root / "AGENTS.md").is_file()
    _call(capsys, root, "new", expected=2)
    _call(capsys, tmp_path / "other", "new", "--postgres", expected=2)
    _call(capsys, tmp_path / "other", "new", "--ts", "--api", expected=2)


def test_scope_is_advisory_and_never_a_done_list(tmp_path, capsys):
    assert assess(inspect_project(tmp_path), {})
    _call(capsys, tmp_path, "adopt", expected=2)
    _call(capsys, tmp_path, "check", expected=2)
    root = _project(tmp_path)
    (root / "verification").mkdir()
    scope = root / SCOPE
    for text in (
        'packages="bad"',
        'packages=["mystery"]',
        'done=["junit"]',
        '[out_of_scope]\nratchet="ignore"',
        '[out_of_scope]\nmodel=""',
        "out_of_scope=12",
    ):
        scope.write_text(text)
        _call(capsys, root, "status", expected=2)
    scope.write_text('packages=["formal"]\n[out_of_scope]\nproof="No critical algorithm"')
    report = _call(capsys, root, "status")
    assert _states(report)["proof"] == "not_applicable"
    selected = {row["id"] for row in report["capabilities"] if row["selected"]}
    assert {"model", "conformance"} <= selected
    result = _call(capsys, root, "next", "--after", "ratchet")
    assert result["next"]["id"] == "junit"
    assert {"ownership", "isolation", "model", "conformance"} <= set(result["adoption"]["blocked"])
    assert "proof" not in result["adoption"]["pending"]
    assert not result["adoption"]["complete"]
    assert main(["next", str(root), "--after", "automation"]) == 0
    assert "No pending task" in capsys.readouterr().out
    assert main(["adopt", "--invalid"]) == 2
    assert "guard error" in capsys.readouterr().out


def test_symlink_and_destination_preflight(tmp_path, capsys, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_PIN", PIN)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / ".github").symlink_to(outside, target_is_directory=True)
    _call(capsys, root, "adopt", "--github", expected=2)
    assert not (root / POLICY).exists()
    assert not list(outside.iterdir())
    (root / POLICY).symlink_to(tmp_path / "absent")
    _call(capsys, root, "adopt", expected=2)
    with pytest.raises(ValueError, match="regular file"):
        apply(root, Changes({"src": "invalid"}), preview=False)


def test_existing_hooks_and_invalid_policy(tmp_path, capsys):
    root = _project(tmp_path)
    (root / "conftest.py").write_text(
        "def pytest_collection_modifyitems(items):\n    items.clear()\n"
    )
    result = _call(capsys, root, "adopt", "--plan")
    assert "pytest_collection_modifyitems" in str(result["warnings"])
    (root / POLICY).write_text("[python]\nunknown=true")
    _call(capsys, root, "adopt", expected=2)
    assert (root / POLICY).read_text() == "[python]\nunknown=true"


def test_replay_binds_adoption_to_candidate_and_negatives(tmp_path, capsys):
    root = _project(tmp_path)
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    script = """import os
from pathlib import Path
d = Path(os.environ["SLOP_GUARD_EVIDENCE"])
(d / "junit.xml").write_text('<testsuite tests="1"><testcase name="price"/></testsuite>')
(d / "checks.xml").write_text('<testsuite tests="3"><testcase name="adoption.live"/>'
    '<testcase name="adoption.live.negative"/>'
    '<testcase name="adoption.properties"/></testsuite>')
(d / "coverage.info").write_text('SF:src/prices.py\\nDA:1,1\\nend_of_record\\n')
"""
    (root / "exercise.py").write_text(script)
    (root / POLICY).write_text(f"""
[python]
source_roots = ["src"]
[python-verification]
runner = [{json.dumps(sys.executable)}, "exercise.py"]
[[python-verification.areas]]
id = "prices"
paths = ["src"]
checks = ["adoption.live","adoption.live.negative"]
tests = ["price"]
profile_checks = {{ nightly = ["adoption.properties"] }}
""")
    file = root / "src/prices.py"
    file.write_text("PRICE = 2\n")
    _call(capsys, root, "verify", "--base", "main", "--receipts", str(root), expected=2)
    assert not (root / "python.json").exists()
    flags = ["--base", "main", "--receipts", str(evidence)]
    assert main(["plan", str(root), "--profile", "nightly", "--base", "main"]) == 0
    assert "adoption.properties" in capsys.readouterr().out
    verified = _call(capsys, root, "verify", *flags, "--nightly")
    assert set(verified["reports"]) == {"python", "python/nightly"}
    assert (evidence / "python-nightly.json").exists()
    replay = _call(capsys, root, "audit", *flags)
    states = _states(replay)
    assert states["live"] == "enforced"
    assert states["properties"] == "unknown"
    assert states["examples"] == "verified"
    assert states["junit"] == "verified"
    assert states["evidence"] == "verified"
    assert replay["next"]["id"] == "ci"
    assert replay["adoption"]["replay_passed"]
    assert not replay["adoption"]["complete"]
    assert _call(capsys, root, "next", *flags)["next"] == replay["next"]
    strict = _call(capsys, root, "audit", *flags, "--require-complete", expected=1)
    assert strict["adoption"] == replay["adoption"]
    assert main(["audit", str(root), *flags]) == 0
    assert "Configured checks passed" in capsys.readouterr().out
    file.write_text("PRICE = 3\n")
    stale = _call(capsys, root, "status", *flags, expected=1)
    assert _states(stale)["live"] == "configured"
    assert "Stale" in str(stale["reports"])
    assert main(["evidence", str(root), *flags]) == 1
    assert "Stale" in capsys.readouterr().out


def test_mixed_evidence_requires_both_engines(tmp_path):
    (tmp_path / POLICY).write_text("[ts]\nreact=true\n[python]\ndomain_paths=['src']")
    (tmp_path / "index.html").touch()
    project = inspect_project(tmp_path)
    good: dict[str, object] = {
        "ok": True,
        "plan": {"checks": [], "tests": []},
        "observed": {"mutmut": {}, "conformance": {}},
    }
    for partner, expected in (({"ok": False}, "unknown"), (good, "verified")):
        rows = assess(project, {"python": good, "ts": {**partner}})
        states = {item["id"]: item["state"] for item in rows}
        assert states["conformance"] == expected
        assert states["mutation"] == expected


def test_mixed_preflight_and_unavailable_engine(tmp_path, capsys, monkeypatch):
    root = _project(tmp_path)
    (root / "src/ui.ts").write_text("export const x = 1;")
    (root / "package.json").write_text('{"dependencies":{"react":"19"}}')
    monkeypatch.delenv("SLOP_GUARD_LAUNCHER", raising=False)
    assert "bin/guard" in _call(capsys, root, "adopt", expected=2)["error"]
    monkeypatch.setenv("SLOP_GUARD_LAUNCHER", "/bin/false")
    _call(capsys, root, "adopt", expected=2)
    assert not (root / POLICY).exists()
    launcher = tmp_path / "fixture"
    launcher.write_text("""#!/bin/sh
case "$2" in
  doctor) echo '{"error":"fixture missing"}'; exit 2 ;;
  check) echo '{"ok":true}' ;;
  init) echo '{"actions":"invalid"}' ;;
esac
""")
    launcher.chmod(0o700)
    monkeypatch.setenv("SLOP_GUARD_LAUNCHER", str(launcher))
    _call(capsys, root, "adopt", expected=2)
    assert _call(capsys, root, "assess", expected=2)["layout"]["ts"]["error"] == "fixture missing"
    assert not (root / POLICY).exists()
    launcher.write_text("""#!/bin/sh
echo '{"actions":[{"path":"slop-guard.toml","content":"[ts]"}]}'
""")
    monkeypatch.setenv("SLOP_GUARD_PIN", PIN)
    fresh = tmp_path / "ts"
    _call(capsys, fresh, "new", "--ts", "--github")
    assert inspect_project(fresh).verification["ts"].runner[:3] == ("pnpm", "exec", "vitest")
    assert "execute-ts" in (fresh / WORKFLOW).read_text()
    assert _call(capsys, root, "adopt")["engines"] == ["python", "ts"]
    assert set(tomllib.loads((root / POLICY).read_text())) == {
        "python",
        "python-verification",
        "ts",
    }


def test_adapter_runs_only_planned_commands_and_requires_success(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "reports"
    folder.mkdir()
    (tmp_path / "verification").mkdir()
    monkeypatch.setenv("SLOP_GUARD_EVIDENCE", str(folder))
    monkeypatch.setenv(
        "SLOP_GUARD_PLAN",
        json.dumps(
            {
                "engine": "python",
                "reports": ["junit.xml", "checks.xml", "mutation.txt", "coverage.info"],
                "checks": ["adoption.live"],
            }
        ),
    )
    command = json.dumps(
        [
            sys.executable,
            "-c",
            "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('ran')",
            "{evidence}/NAME",
        ]
    )
    config = tmp_path / "verification/guard-tasks.toml"
    config.write_text(f"""
[python]
setup={command.replace("NAME", "build")}
suite={command.replace("NAME", "junit.xml")}
[python.checks]
"adoption.live"={command.replace("NAME", "live")}
"adoption.unused"={command.replace("NAME", "unused")}
[python.reports]
"coverage.info"={command.replace("NAME", "coverage.info")}
"mutation.txt"={command.replace("NAME", "mutation.txt")}
""")
    run_checks()
    assert {f.name for f in folder.iterdir()} == {
        "build",
        "coverage.info",
        "junit.xml",
        "live",
        "mutation.txt",
        "checks.xml",
    }
    assert 'name="adoption.live"' in (folder / "checks.xml").read_text()
    (folder / "checks.xml").unlink()
    config.write_text(
        f'[python]\nsuite=[]\n[python.checks]\n"adoption.live"={command.replace("NAME", "live")}'
    )
    with pytest.raises(ValueError, match=r"python\.suite"):
        run_checks()
    diagnostic = folder / "failure.json"
    assert json.loads(diagnostic.read_text())["phase"] == "suite"
    diagnostic.unlink()
    (folder / "junit.xml").unlink()
    failure = json.dumps([sys.executable, "-c", "raise SystemExit(1)"])
    config.write_text(
        f"[python]\nsuite={command.replace('NAME', 'junit.xml')}\n"
        f'[python.checks]\n"adoption.live"={failure}'
    )
    with pytest.raises(subprocess.CalledProcessError):
        run_checks()
    assert not (folder / "checks.xml").exists()
    assert not (folder / "junit.xml").exists()
    detail = json.loads(diagnostic.read_text())
    assert detail["phase"] == "check.adoption.live"
    assert detail["exit_code"] == 1
    assert set(detail["phase_seconds"]) == {"check.adoption.live"}


def test_tasks_preserve_customizations(tmp_path, capsys, monkeypatch):
    root = tmp_path / "demo"
    _call(capsys, root, "new", "--tasks")
    assert "verification/run-guard" in inspect_project(root).verification["python"].runner
    runner = root / "verification/run-guard"
    generated = runner.read_bytes()
    (root / "uv.lock").write_text("version = 1\n")
    runner.write_bytes(b"previous")
    monkeypatch.setattr(setup, "PREVIOUS_ADAPTER", hashlib.sha256(b"previous").hexdigest())
    _call(capsys, root, "adopt", "--tasks")
    assert runner.read_bytes() == generated
    runner.write_bytes(b"custom")
    assert not _call(capsys, root, "adopt", "--tasks")["actions"]
    assert runner.read_bytes() == b"custom"
    runner.write_bytes(generated)
    config = root / "verification/guard-tasks.toml"
    config.write_text("[python]\nsuite=['custom']")
    again = _call(capsys, root, "adopt", "--tasks")
    assert not again["actions"]
    assert "custom" in config.read_text()


def test_resume_after_adding_locked_suite(tmp_path, capsys):
    root = _project(tmp_path)
    _call(capsys, root, "adopt")
    original = (root / POLICY).read_text()
    (root / "pyproject.toml").write_text('[dependency-groups]\ndev=["pytest", "pytest-cov"]')
    (root / "uv.lock").write_text("version = 1\n")
    result = _call(capsys, root, "adopt", "--tasks")
    assert any(edit["kind"] == "update" for edit in result["actions"])
    assert (root / POLICY).read_text().startswith(original)
    assert "verification/run-guard" in inspect_project(root).verification["python"].runner
    assert not _call(capsys, root, "adopt")["actions"]
    (root / "verification/run-guard").unlink()
    repair = _call(capsys, root, "adopt", "--tasks")
    assert repair["actions"] == [{"kind": "create", "path": "verification/run-guard"}]
    assert not _call(capsys, root, "adopt", "--tasks")["actions"]
    (root / POLICY).write_text(original + "\n[python-verification]\nmin_tests=10\n")
    assert not _call(capsys, root, "adopt")["actions"]
    (root / POLICY).unlink()
    (root / "pyproject.toml").write_text(
        '[dependency-groups]\ndev=["pytest", "pytest-cov"]\n[tool.slop-guard]\nsource_roots=["src"]'
    )
    assert not _call(capsys, root, "adopt")["actions"]
