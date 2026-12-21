"""Make Python subprocess coverage observable without replacing existing coverage settings."""

import json
import tomllib

from packaging.version import Version

from slop_guard.adoption.inventory import Project, read, table

TEST = '''"""Exercise command entry points in subprocesses measured by pytest-cov."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize("command", %s)
def test_guard_cli_help(command: str) -> None:
    script = (
        "from importlib.metadata import entry_points; import sys; "
        "entry = next(iter(entry_points(group='console_scripts', name=sys.argv.pop(1)))); "
        "sys.exit(entry.load()())"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, command, "--help"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() or result.stderr.strip()
'''


def _supports_patch(project: Project) -> bool:
    manager = project.manager("python")
    if not manager:
        return False
    locked = tomllib.loads(read(project.root, manager.lock))
    versions = {
        package["name"]: Version(package["version"])
        for package in locked.get("package", [])
        if package.get("name") in {"coverage", "pytest-cov"} and "version" in package
    }
    return versions.get("coverage", Version("0")) >= Version("7.10") and versions.get(
        "pytest-cov", Version("0")
    ) >= Version("7")


def _enable(text: str, settings: dict[str, object]) -> str:
    if "run" not in settings:
        return text.rstrip("\n") + '\n\n[tool.coverage.run]\npatch = ["subprocess"]\n'
    if "patch" in table(settings["run"]):
        return text
    return text.replace("[tool.coverage.run]\n", '[tool.coverage.run]\npatch = ["subprocess"]\n', 1)


def subprocess_coverage(
    project: Project, commands: tuple[str, ...], warnings: list[str]
) -> dict[str, str]:
    changes = {}
    test = "tests/test_guard_cli.py"
    if "tests" in {path.split("/")[0] for path in project.files} and test not in project.files:
        changes[test] = TEST % json.dumps(commands, ensure_ascii=False)
    else:
        warnings.append("Verify a real subprocess test is collected for each CLI.")
    path = "pyproject.toml"
    original = read(project.root, path)
    tool = tomllib.loads(original).get("tool", {})
    if not _supports_patch(project) or project.files & {".coveragerc", "setup.cfg", "tox.ini"}:
        warnings.append("Check subprocess coverage manually against the locked toolchain.")
        return changes
    updated = _enable(original, tool.get("coverage", {}))
    try:
        coverage = tomllib.loads(updated)["tool"]["coverage"]
    except tomllib.TOMLDecodeError:
        warnings.append("Preserved inline coverage settings. Configure subprocess coverage.")
        return changes
    if "subprocess" not in coverage.get("run", {}).get("patch", []):
        warnings.append(
            "Preserved existing coverage settings. Add subprocess to coverage.run.patch."
        )
    elif updated != original:
        changes[path] = updated
    return changes
