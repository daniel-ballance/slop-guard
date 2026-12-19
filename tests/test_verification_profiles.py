"""Tests for descriptive scenarios, opt-in verification profiles, and UI asset mapping."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from slop_guard.cli import main
from slop_guard.config import parse_config_text

PORTABLE_RUNNER = """
import json
import os
from pathlib import Path

out = Path(os.environ["SLOP_GUARD_EVIDENCE"])
plan = json.loads(os.environ["SLOP_GUARD_PLAN"])
if "junit.xml" in plan["reports"]:
    out.joinpath("junit.xml").write_text('<testsuite><testcase name="unit_case"/></testsuite>')
if "checks.xml" in plan["reports"]:
    cases = "".join(f'<testcase name="{name}"/>' for name in plan["checks"])
    out.joinpath("checks.xml").write_text(f"<testsuite>{cases}</testsuite>")
if "coverage.info" in plan["reports"]:
    out.joinpath("coverage.info").write_text("SF:src/tui/app.py\\nDA:1,1\\nend_of_record\\n")
"""

PROFILE_RUNNER = """
import json
import os
from pathlib import Path

out = Path(os.environ["SLOP_GUARD_EVIDENCE"])
plan = json.loads(os.environ["SLOP_GUARD_PLAN"])
Path("profile_marker.txt").write_text(plan["profile"] or "") if os.environ.get("MARK") else None
cases = "".join(f'<testcase name="{name}"/>' for name in plan["checks"])
out.joinpath("checks.xml").write_text(f"<testsuite>{cases}</testsuite>")
"""

POLICY = f"""
[python]
source_roots = ["src"]
test_roots = ["tests"]

[python-verification]
runner = [{json.dumps(sys.executable)}, "portable.py"]

[python-verification.profiles.providers]
runner = [{json.dumps(sys.executable)}, "providers.py"]

[python-verification.profiles.inherit_check]

[[python-verification.areas]]
id = "tui"
paths = ["src/tui"]
needs = ["shared"]
tests = ["unit_case"]
checks = ["tmux_smoke"]
scenarios = [
  "Launch app interactively and confirm modal focus returns to composer",
]
profile_checks = {{ providers = ["live_provider_turn"], inherit_check = ["inherited_live"] }}

[[python-verification.areas]]
id = "shared"
paths = ["src/shared"]
scenarios = ["Verify shared state survives restart"]

[[python-verification.areas]]
id = "core"
paths = ["src/core"]
tests = ["unit_case"]
"""


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    for rel in ("src/tui", "src/shared", "src/core", "src/unmapped", "tests"):
        (root / rel).mkdir(parents=True)
    (root / "slop-guard.toml").write_text(POLICY)
    (root / "portable.py").write_text(PORTABLE_RUNNER)
    (root / "providers.py").write_text(PROFILE_RUNNER)
    (root / "src/tui/app.py").write_text("VALUE = 1\n")
    (root / "src/tui/styles.tcss").write_text("Screen { background: black; }\n")
    (root / "src/shared/state.py").write_text("STATE = 1\n")
    (root / "src/core/engine.py").write_text("ENGINE = 1\n")
    (root / "tests/test_app.py").write_text("def test_unit_case():\n    assert True\n")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.org")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    return root


def _run(capsys: pytest.CaptureFixture[str], root: Path, command: str, code: int = 0, *args: str):
    status = main([command, str(root), "--base", "HEAD", "--json", *args])
    output = json.loads(capsys.readouterr().out)
    assert status == code, output
    return output


def test_scenarios_and_profiles_plan_verify_and_coexist(project: Path, capsys):
    (project / "src/tui/app.py").write_text("VALUE = 2\n")
    default_plan = _run(capsys, project, "plan")["plan"]
    assert default_plan["profile"] is None
    assert default_plan["checks"] == ["tmux_smoke"]
    assert default_plan["scenarios"] == [
        "Launch app interactively and confirm modal focus returns to composer",
        "Verify shared state survives restart",
    ]
    assert default_plan["available_profiles"] == {
        "inherit_check": ["inherited_live"],
        "providers": ["live_provider_turn"],
    }

    assert main(["plan", str(project), "--base", "HEAD"]) == 0
    text = capsys.readouterr().out
    assert "scenario  Launch app interactively" in text
    assert "profile providers  live_provider_turn" in text

    default_verify = _run(capsys, project, "verify")
    profile_verify = _run(capsys, project, "verify", 0, "--profile", "providers")
    assert profile_verify["plan"]["profile"] == "providers"
    assert profile_verify["plan"]["reports"] == ["checks.xml"]
    assert profile_verify["plan"]["checks"] == ["live_provider_turn"]
    assert profile_verify["plan"]["lines"] == {}
    assert profile_verify["receipt"] != default_verify["receipt"]
    assert profile_verify["receipt"].endswith("-providers.json")

    assert _run(capsys, project, "evidence")["ok"] is True
    assert _run(capsys, project, "evidence", 0, "--profile", "providers")["ok"] is True

    inherited = _run(capsys, project, "verify", 0, "--profile", "inherit_check")
    assert inherited["plan"]["runner"] == [sys.executable, "portable.py"]
    assert inherited["observed"]["checks"]["cases"] == ["inherited_live"]


def test_profile_skips_runner_when_unmatched_and_full_runs_all(project: Path, capsys):
    (project / "src/core/engine.py").write_text("ENGINE = 2\n")
    unmatched = _run(capsys, project, "verify", 0, "--profile", "providers")
    assert unmatched["plan"]["reports"] == []
    assert "receipt" not in unmatched

    full = _run(capsys, project, "verify", 0, "--profile", "providers", "--full")
    assert full["plan"]["checks"] == ["live_provider_turn"]
    assert full["observed"]["checks"]["cases"] == ["live_provider_turn"]


def test_profile_errors_and_invalid_policy(project: Path, capsys):
    bad = _run(capsys, project, "plan", 2, "--profile", "missing")
    assert bad["error_code"] == "invalid_input"
    assert "providers" in bad["error"]

    dup = _run(capsys, project, "plan", 2, "--profile", "providers", "--profile", "inherit_check")
    assert "at most one --profile" in dup["error"]

    (project / "src/tui/app.py").write_text("VALUE = 2\n")
    (project / "providers.py").write_text(
        PROFILE_RUNNER.replace("plan['checks']", "['wrong']").replace('plan["checks"]', '["wrong"]')
    )
    failed = _run(capsys, project, "verify", 1, "--profile", "providers")
    assert "live_provider_turn" in str(failed["missing"])

    assert main(["plan", str(project), "--base", "HEAD", "--profile", "providers"]) == 0
    assert "profile providers" in capsys.readouterr().out

    (project / "slop-guard.toml").write_text("[python]\n")
    _git(project, "commit", "-am", "no profiles")
    none_err = _run(capsys, project, "plan", 2, "--profile", "providers")
    assert "none" in none_err["error"]


@pytest.mark.parametrize(
    "invalid",
    [
        'areas=[{id="x", scenarios="not a list"}]',
        'areas=[{id="x", scenarios=[""]}]',
        'areas=[{id="x", profile_checks={bad..name=["c"]}}]',
        'areas=[{id="x", profile_checks={"has space"=["c"]}}]',
        'areas=[{id="x", profile_checks={ios=[]}}]',
        'profiles={ios={unknown=["x"]}}',
        'profiles={"../bad"={runner=["echo"]}}',
    ],
)
def test_rejects_invalid_profile_and_scenario_policy(invalid: str):
    with pytest.raises((TypeError, ValueError)):
        parse_config_text(None, slop_guard_toml_text="[python.verification]\n" + invalid)


def test_ui_assets_require_mapping_without_lcov(project: Path, capsys):
    (project / "src/tui/styles.tcss").write_text("Screen { background: blue; }\n")
    mapped = _run(capsys, project, "verify")
    assert mapped["plan"]["unmapped"] == []
    assert mapped["plan"]["lines"] == {}
    assert "coverage.info" not in mapped["plan"]["reports"]
    assert "checks.xml" in mapped["plan"]["reports"]

    (project / "src/unmapped/theme.tcss").write_text("Screen { color: red; }\n")
    blocked = _run(capsys, project, "plan", 1)
    assert blocked["plan"]["unmapped"] == ["src/unmapped/theme.tcss"]
    assert "Owner classification needed" in str(blocked["missing"])
