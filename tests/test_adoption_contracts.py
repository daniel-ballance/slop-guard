"""Installed consumers must reject wrong values, disappeared interfaces and unrelated crashes."""

import json
import subprocess
import sys

import pytest

from slop_guard.adoption import contracts, provision, rule_runner, rules
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Changes, apply

CASES = """
[[python.api]]
module = "math"
function = "isqrt"
args = [16]
expected = 4

[[python.cli]]
command = "show"
args = ["-c","print(42)"]
json = 42
"""


def test_installed_examples_with_negative_control(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname="math"\n[build-system]\n[project.scripts]\nshow="math:main"\n'
    )
    (tmp_path / "verification").mkdir()
    (tmp_path / rules.MANIFEST).write_text(CASES)
    (tmp_path / TASKS).write_text("[python]\n[python.checks]\n")
    (tmp_path / ADAPTER).write_text(provision.launcher("runner"))
    (tmp_path / POLICY).write_text(
        f"[python-verification]\nrunner={json.dumps(TASK_RUNNER)}\n[python]\n"
    )
    changes = Changes()
    provision.provision(inspect_project(tmp_path), changes)
    apply(tmp_path, changes, preview=False)
    project = inspect_project(tmp_path)

    def consumer(work, *_):
        folder = work / "consumer/bin"
        folder.mkdir(parents=True)
        for name in ("python", "show"):
            (folder / name).symlink_to(sys.executable)

    monkeypatch.setattr(contracts, "_wheel", consumer)
    for key in ("contract.live", "contract.library"):
        rule_runner.execute(project, "python", key)
    names = ["contract.live", "contract.library"]
    report: dict[str, object] = {
        "ok": True,
        "plan": {"checks": names},
        "observed": {"checks": {"cases": names}},
    }
    assert set(rules.challenged(project, {"python": report})) == {"live", "library"}
    (tmp_path / rules.MANIFEST).write_text(CASES.replace("json = 42", "json = 42.0"))
    with pytest.raises(ValueError, match=r"expected 42\.0"):
        rule_runner.execute(project, "python", "contract.live")
    with pytest.raises(ValueError, match="at least one"):
        contracts.contracts(project, {}, "contract.live")
    (tmp_path / rules.MANIFEST).write_text(CASES.replace("isqrt", "missing"))
    with pytest.raises(ValueError, match="AttributeError"):
        rule_runner.execute(project, "python", "contract.library")


def test_contract_rejections_and_error_stream(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="public module"):
        contracts._api(tmp_path, {}, ())
    with pytest.raises(ValueError, match="shipped command"):
        contracts._cli(tmp_path, {"command": "../bad"}, ("../bad",))
    case = {"module": "math", "function": "isqrt", "args": [4], "expected": 2}

    def fake_run(_path, args):
        return subprocess.CompletedProcess(args, 0, "2", "")

    monkeypatch.setattr(contracts, "_run", fake_run)
    with pytest.raises(ValueError, match="Removing"):
        contracts._api(tmp_path, case, ("math",))
    with pytest.raises(ValueError, match="Withholding"):
        contracts._expect_missing(tmp_path / "show", [])
    monkeypatch.undo()
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "show").symlink_to(sys.executable)
    failing = {
        "command": "show",
        "args": ["-c", "raise SystemExit('invalid weight')"],
        "stdout": "",
        "exit": 1,
        "stderr_contains": "invalid weight",
    }
    contracts._cli(folder, failing, ("show",))
    with pytest.raises(ValueError, match="Expected stderr"):
        contracts._cli(folder, {**failing, "stderr_contains": "other"}, ("show",))

    def unrelated(*_):
        raise FileNotFoundError(2, "missing", "another")

    monkeypatch.setattr(contracts, "_run", unrelated)
    with pytest.raises(FileNotFoundError, match="another"):
        contracts._expect_missing(folder / "show", [])


def test_installed_defaults_need_an_ordinary_success_without_the_option(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project.scripts]\nquote="app:main"\nother="external:run"\n'
    )
    script = tmp_path / "app.py"
    script.write_text(
        "def main():\n"
        "    p = argparse.ArgumentParser()\n"
        "    p.add_argument('item')\n"
        "    p.add_argument('--file', required=True, default='a')\n"
        "    p.add_argument('-z', '--zone', default='local')\n"
        "    p.parse_args()\n"
    )
    project = inspect_project(tmp_path)
    cases: list[dict] = [
        {"command": "quote", "args": args}
        for args in (["--zone=far"], ["-zfar"], ["--zon", "far"], ["--help"])
    ]
    cases.extend([{"command": "quote", "args": [], "exit": 2}, {"command": "other", "args": []}])
    with pytest.raises(ValueError, match="quote omitting -z/--zone"):
        contracts.check_defaults(project, cases)
    contracts.check_defaults(project, [*cases, {"command": "quote", "args": ["--", "-z"]}])
    for source in ("def main(): pass", "def main(): p.add_subparsers()", "def other(): pass", "x("):
        script.write_text(source)
        contracts.check_defaults(project, cases)
