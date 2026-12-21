"""Drive declared public examples against an installed wheel outside the source tree."""

import json
import re
import subprocess
import tempfile
from pathlib import Path

from slop_guard.adoption.consumer import _wheel
from slop_guard.adoption.defaults import check_defaults
from slop_guard.adoption.interfaces import distributions
from slop_guard.adoption.inventory import Project, table
from slop_guard.adoption.local import CheckError, FailureKind

CALL = """import importlib, json, sys
case = json.loads(sys.argv[1])
module = importlib.import_module(case["module"])
name = case["function"]
if sys.argv[2] == "remove":
    delattr(module, name)
function = getattr(module, name)
actual = function(*case["args"], **case.get("kwargs", {}))
print(json.dumps(actual, allow_nan=False))
"""


def _compare(actual: object, expected: object) -> None:
    if json.dumps(actual, sort_keys=True, allow_nan=False) != json.dumps(
        expected, sort_keys=True, allow_nan=False
    ):
        msg = f"Installed contract expected {expected!r}, got {actual!r}"
        raise CheckError(FailureKind.CONTRACT_MISMATCH, msg)


def _run(binary: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(binary), *args],
        cwd=binary.parent.parent,
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )


def _cli(folder: Path, case: dict, commands: tuple[str, ...]) -> None:
    name, args = case.get("command"), case.get("args")
    if (
        case.keys() - {"command", "args", "exit", "stdout", "json", "stderr_contains"}
        or name not in commands
        or not re.fullmatch(r"[\w][\w.+-]*", name)
        or not isinstance(args, list)
        or not all(isinstance(arg, str) for arg in args)
        or type(case.get("exit", 0)) is not int
        or ("stdout" in case) == ("json" in case)
        or not isinstance(case.get("stderr_contains", ""), str)
    ):
        msg = "Specify a shipped command, args, stdout or json and optional exit, stderr_contains."
        raise ValueError(msg)
    path = folder / name
    result = _run(path, args)
    _compare(result.returncode, case.get("exit", 0))
    if "stderr_contains" in case:
        if not case["stderr_contains"] or case["stderr_contains"] not in result.stderr:
            msg = f"Expected stderr to contain {case['stderr_contains']!r}, got {result.stderr!r}"
            raise CheckError(FailureKind.CONTRACT_MISMATCH, msg)
    else:
        _compare(result.stderr, "")
    if "json" in case:
        _compare(json.loads(result.stdout), case["json"])
    else:
        _compare(result.stdout, case["stdout"])
    missing = folder.parent / "withheld"
    path.rename(missing)
    try:
        _expect_missing(path, args)
    finally:
        missing.rename(path)


def _expect_missing(path: Path, args: list[str]) -> None:
    try:
        _run(path, args)
    except FileNotFoundError as exc:
        if exc.filename == str(path):
            return
        raise
    msg = "Withholding the installed command did not break the journey."
    raise ValueError(msg)


def _api(folder: Path, case: dict, imports: tuple[str, ...]) -> None:
    module, name = case.get("module"), case.get("function")
    if (
        case.keys() - {"module", "function", "args", "kwargs", "expected"}
        or not isinstance(module, str)
        or module.split(".")[0] not in imports
        or not isinstance(name, str)
        or not name.isidentifier()
        or name.startswith("_")
        or not isinstance(case.get("args"), list)
        or not isinstance(case.get("kwargs", {}), dict)
        or "expected" not in case
    ):
        msg = "Specify a public module, function, args, optional kwargs and expected result."
        raise ValueError(msg)
    args = ["-I", "-c", CALL, json.dumps(case)]
    result = _run(folder / "python", [*args, "call"])
    if result.returncode:
        raise ValueError(result.stderr)
    _compare(json.loads(result.stdout), case["expected"])
    removed = _run(folder / "python", [*args, "remove"])
    if removed.returncode != 1 or f"has no attribute '{name}'" not in removed.stderr:
        msg = f"Removing {name} did not break the consumer as expected. {removed.stderr}"
        raise ValueError(msg)


def contracts(project: Project, settings: dict, key: str) -> None:
    section = "api" if key == "contract.library" else "cli"
    cases = settings.get(section)
    distribution = distributions(project).get("python")
    if not isinstance(cases, list) or not cases or not distribution:
        msg = f"Declare at least one [[python.{section}]] for an installable project."
        raise ValueError(msg)
    with tempfile.TemporaryDirectory() as temp:
        _wheel(Path(temp), [], [])
        folder = Path(temp) / "consumer/bin"
        for case in cases:
            if section == "api":
                _api(folder, table(case), distribution.imports)
            else:
                _cli(folder, table(case), distribution.commands)
        if section == "cli":
            check_defaults(project, cases)
