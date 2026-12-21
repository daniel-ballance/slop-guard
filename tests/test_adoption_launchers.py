"""Generated launcher stubs fail clearly, upgrade cleanly, and keep strict attestation."""

import hashlib
import json
import os
import stat
import subprocess
import sys

import pytest
from adoption_fixtures import GOOD, project, update

from slop_guard.adoption import (
    automation,
    cli,
    diagnostics,
    launchers,
    provision,
    rules,
    runtime,
    setup,
)
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.setup import Changes, Options, apply, propose

OLD_RUNTIME = (
    '"""Use the Slop Guard runtime selected by the verification job."""\n'
    "import os\n"
    "import sys\n"
    "\n"
    'args = ["{task}", sys.executable, *sys.argv[1:]]\n'
    'if python := os.getenv("SLOP_GUARD_SCANNER_PYTHON"):\n'
    '    os.execv(python, [python, "-I", "-m", "slop_guard.adoption.runtime", *args])\n'
    'guard = os.getenv("SLOP_GUARD_LAUNCHER", "guard")\n'
    'os.execvp(guard, [guard, "runtime", *args])\n'
)

OLD_BRIDGE = (
    '"""Delegate to the same isolated Slop Guard installation that started verification."""\n'
    "import os\n"
    "import sys\n"
    "\n"
    'if python := os.getenv("SLOP_GUARD_SCANNER_PYTHON"):\n'
    '    entry = "from slop_guard.adoption.rule_runner import main; sys.exit(main())"\n'
    '    os.execv(python, [python, "-I", "-c", "import sys; " + entry, *sys.argv[1:]])\n'
    'guard = os.getenv("SLOP_GUARD_LAUNCHER", "guard")\n'
    'os.execvp(guard, [guard, "rules", *sys.argv[1:]])\n'
)

STUBS = (
    (launchers.ADAPTER, runtime.launcher("runner"), OLD_RUNTIME.format(task="runner")),
    (launchers.CONSUMER, runtime.launcher("installed"), OLD_RUNTIME.format(task="installed")),
    (launchers.LOCAL, automation.template(), OLD_RUNTIME.format(task="local")),
    (launchers.BRIDGE, rules.LAUNCH, OLD_BRIDGE),
)


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "")}
    if extra is not None:
        env.update(extra)
    return env


def test_predecessor_digests_match_known_hashes():
    expected = {
        launchers.ADAPTER: "556ee649681ff8a4121b98b097ae7f6fd69779a97e544a5cfbfdfd99b64a15b9",
        launchers.CONSUMER: "02bc2d5d47b4e22841f152c9e299e3d0709de1357d09d2e9fa9c14e37f708dbb",
        launchers.LOCAL: "df47a3a42a21db2c23163d8cb7a65e71a6938eda27ba712244cb0ef97025d05c",
        launchers.BRIDGE: "93541ea1bcbfd8e7f7ab7b17822cb902149cb78f492fce8058f345b176e4a850",
    }
    for path, _current, old in STUBS:
        assert hashlib.sha256(old.encode()).hexdigest() == expected[path]


@pytest.mark.parametrize(("rel", "content", "_old"), STUBS)
def test_stub_missing_or_invalid_launchers_exit_127_without_traceback(tmp_path, rel, content, _old):
    stub = tmp_path / rel
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text(content, encoding="utf-8")

    missing = subprocess.run(
        [sys.executable, "-I", str(stub), "python", "history"],
        capture_output=True,
        text=True,
        env=_clean_env({"PATH": str(tmp_path / "empty-bin")}),
        check=False,
    )
    assert missing.returncode == 127
    assert "SLOP_GUARD_LAUNCHER" in missing.stderr
    assert "bin/guard install" in missing.stderr
    assert "Traceback" not in missing.stderr

    non_exec = tmp_path / "not-executable"
    non_exec.write_text("#!/bin/sh\nexit 0\n")
    non_exec.chmod(0o644)
    for bad_launcher in (str(tmp_path / "no-such-guard"), str(non_exec), ""):
        res = subprocess.run(
            [sys.executable, "-I", str(stub), "python", "history"],
            capture_output=True,
            text=True,
            env=_clean_env({"SLOP_GUARD_LAUNCHER": bad_launcher}),
            check=False,
        )
        assert res.returncode == 127
        assert "SLOP_GUARD_LAUNCHER" in res.stderr
        assert "bin/guard install" in res.stderr
        assert "Traceback" not in res.stderr

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake_guard = bin_dir / "guard"
    fake_guard.write_text("#!/bin/sh\necho FALLBACK_RAN\nexit 0\n")
    fake_guard.chmod(0o755)
    bad_py = subprocess.run(
        [sys.executable, "-I", str(stub), "python", "history"],
        capture_output=True,
        text=True,
        env=_clean_env(
            {
                "PATH": str(bin_dir),
                "SLOP_GUARD_SCANNER_PYTHON": str(tmp_path / "missing-python"),
            }
        ),
        check=False,
    )
    assert bad_py.returncode == 127
    assert "SLOP_GUARD_SCANNER_PYTHON" in bad_py.stderr
    assert "FALLBACK_RAN" not in bad_py.stdout
    assert "Traceback" not in bad_py.stderr


@pytest.mark.parametrize(("rel", "content", "_old"), STUBS)
def test_stub_positive_launcher_and_scanner_python_precedence(tmp_path, rel, content, _old):
    stub = tmp_path / rel
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text(content, encoding="utf-8")

    wrapper = tmp_path / "fake-guard"
    wrapper.write_text(
        f"#!{sys.executable}\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\nsys.exit(7)\n"
    )
    wrapper.chmod(0o755)
    via_launcher = subprocess.run(
        [sys.executable, "-I", str(stub), "arg1", "arg2"],
        capture_output=True,
        text=True,
        env=_clean_env({"SLOP_GUARD_LAUNCHER": str(wrapper)}),
        check=False,
    )
    assert via_launcher.returncode == 7
    forwarded = json.loads(via_launcher.stdout)
    assert forwarded[-2:] == ["arg1", "arg2"]
    assert forwarded[0] == ("rules" if rel == launchers.BRIDGE else "runtime")

    scanner_py = tmp_path / "fake-python"
    scanner_py.write_text(
        f"#!{sys.executable}\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\nsys.exit(9)\n"
    )
    scanner_py.chmod(0o755)
    via_python = subprocess.run(
        [sys.executable, "-I", str(stub), "arg1"],
        capture_output=True,
        text=True,
        env=_clean_env(
            {
                "SLOP_GUARD_LAUNCHER": str(wrapper),
                "SLOP_GUARD_SCANNER_PYTHON": str(scanner_py),
            }
        ),
        check=False,
    )
    assert via_python.returncode == 9
    assert "arg1" in json.loads(via_python.stdout)


def test_all_four_predecessor_stubs_upgrade_cleanly_and_preserve_customs(tmp_path, capsys):
    (tmp_path / "src/parcel").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src/parcel/__init__.py").write_text("def x():\n    return 1\n")
    (tmp_path / "src/parcel/cli.py").write_text("def main():\n    return 0\n")
    (tmp_path / "tests/test_parcel.py").write_text("def test_ok():\n    assert True\n")
    (tmp_path / "uv.lock").write_text("version = 1\n")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="parcel"\nversion="1.0"\n'
        '[project.scripts]\nparcel="parcel.cli:main"\n'
        '[dependency-groups]\ndev=["pytest","pytest-cov"]\n'
    )
    initial = propose(inspect_project(tmp_path), Options(tasks=True))
    apply(tmp_path, initial, preview=False)
    update(tmp_path)
    for rel, _current, old in STUBS:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(old, encoding="utf-8")
        path.chmod(0o750)

    preview = propose(inspect_project(tmp_path), Options(tasks=True))
    assert not any("Preserved custom" in w for w in preview.warnings)
    for rel, current, _old in STUBS:
        assert preview.contents[rel] == current

    actions = apply(tmp_path, preview, preview=False)
    assert {a["path"] for a in actions} >= {rel for rel, _, _ in STUBS}
    for rel, current, _old in STUBS:
        path = tmp_path / rel
        assert path.read_text(encoding="utf-8") == current
        assert stat.S_IMODE(path.stat().st_mode) == 0o750

    again = propose(inspect_project(tmp_path), Options(tasks=True))
    assert not any(rel in again.contents for rel, _, _ in STUBS)

    for rel, _current, old in STUBS:
        (tmp_path / rel).write_text(old + " ", encoding="utf-8")
    custom_changes = Changes()
    provision.provision(inspect_project(tmp_path), custom_changes)
    assert not any(rel in custom_changes.contents for rel, _, _ in STUBS)
    assert cli.main(["adopt", str(tmp_path), "--plan", "--json"]) == 0
    planned = json.loads(capsys.readouterr().out)
    assert not any(a["path"] in {rel for rel, _, _ in STUBS} for a in planned["actions"])

    (tmp_path / launchers.ADAPTER).write_text(runtime.launcher("runner"), encoding="utf-8")
    (tmp_path / launchers.BRIDGE).write_text(OLD_BRIDGE, encoding="utf-8")
    bridge_upgrade = Changes()
    provision.provision(inspect_project(tmp_path), bridge_upgrade)
    assert bridge_upgrade.contents[launchers.BRIDGE] == rules.LAUNCH

    target = tmp_path / "other.py"
    target.write_text(OLD_BRIDGE)
    (tmp_path / launchers.BRIDGE).unlink()
    (tmp_path / launchers.BRIDGE).symlink_to(target)
    with pytest.raises(ValueError, match="Refusing symlink"):
        rules.generated_bridge(tmp_path)


def test_attestation_paths_still_require_exact_current_template(tmp_path):
    project(tmp_path)
    (tmp_path / "uv.lock").write_text("version = 1\n")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="parcel"\nversion="1.0"\n[project.scripts]\nparcel="parcel.cli:main"\n'
    )
    (tmp_path / "src/parcel").mkdir(parents=True)
    (tmp_path / "src/parcel/__init__.py").write_text("def x():\n    return 1\n")
    (tmp_path / "src/parcel/cli.py").write_text("def main():\n    return 0\n")
    (tmp_path / "src/rates.py").unlink()
    (tmp_path / setup.POLICY).write_text(
        f"[python-verification]\nrunner={json.dumps(setup.TASK_RUNNER)}\n"
        '[python]\nsource_roots=["src/parcel"]\ntest_roots=["tests"]\nmax_function_loc=60\n'
    )
    (tmp_path / rules.MANIFEST).write_text(f"[python.ci]\nargv={json.dumps(GOOD)}\n")
    candidate = update(tmp_path)
    assert automation.boundary_target(candidate) == "parcel.cli"

    (tmp_path / launchers.LOCAL).write_text(OLD_RUNTIME.format(task="local"))
    assert automation.generated_local(inspect_project(tmp_path))
    assert automation.boundary_target(inspect_project(tmp_path)) is None

    report: dict[str, object] = {
        "ok": True,
        "plan": {"checks": ["adoption.ci", "adoption.history", "challenge.history"]},
        "observed": {"checks": {"cases": ["adoption.ci", "adoption.history", "challenge.history"]}},
    }
    assert rules._confirmed(candidate, "python", report) == {"ci", "history"}
    (tmp_path / launchers.BRIDGE).write_text(OLD_BRIDGE)
    assert rules.generated_bridge(tmp_path)
    assert rules._confirmed(candidate, "python", report) == set()
    plan = {"engine": "python", "checks": ["adoption.ci"], "reports": ["checks.xml"]}
    kind = diagnostics._check_kind(
        inspect_project(tmp_path),
        plan,
        "adoption.ci",
        rules.command("python", "ci"),
        81,
    )
    assert kind == "check_failed"
