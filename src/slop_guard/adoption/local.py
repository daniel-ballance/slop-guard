"""Run scanner-owned controls in an isolated project job."""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable
from enum import IntEnum
from pathlib import Path

from slop_guard.adoption import fragments, preparation
from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.preparation import _fixture
from slop_guard.adoption.stacks import DEFAULTS, MANAGERS, Manager


class FailureKind(IntEnum):
    STALE_PROBE = 81
    FAILED_CONTROL = 82
    MISSED_DEFECT = 83
    WRONG_FAILURE = 84
    CONTRACT_MISMATCH = 85
    PREPARATION_FAILED = 86
    BRITTLE_CHECK = 87
    DISCONNECTED_NEGATIVE = 88
    CI_FAILED = 89


class CheckError(ValueError):
    def __init__(self, kind: FailureKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def prepare(engine: str, steps: list[list[str]], run: Callable[[list[str]], object]) -> None:
    if not steps:
        return
    start = time.monotonic()
    try:
        for args in steps:
            run(args)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        msg = (
            f"Clean checkout preparation failed before the control. Review [{engine}] prepare "
            f"in {TASKS} and the frozen lock check. {exc}"
        )
        raise CheckError(FailureKind.PREPARATION_FAILED, msg) from exc
    finally:
        sys.stdout.write(f"Guard preparation {time.monotonic() - start:.6f}s\n")


def _run(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    for name in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH", "PYTHONOPTIMIZE"):
        env.pop(name, None)
    if root != Path.cwd():
        env = preparation.environment("local")
    return subprocess.run(
        args,
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        stdin=subprocess.DEVNULL,
    )


def _success(root: Path, args: list[str]) -> None:
    result = _run(root, args)
    if result.returncode:
        raise ValueError(result.stderr + result.stdout)


def _unpinned(text: str) -> list[str]:
    findings = []
    for line in text.splitlines():
        match = re.match(r"""^\s*(?:-\s*)?["']?uses["']?\s*:\s*(.*)""", line)
        if match:
            ref = match[1].split(" #", 1)[0].strip().strip("'\"")
            if ref.startswith("./") or re.fullmatch(r"[^\s@]+@[a-fA-F0-9]{40}", ref):
                continue
            if not re.fullmatch(r"docker://\S+@sha256:[a-f0-9]{64}", ref):
                findings.append(ref)
    return findings


def _supply(engine: str, manager: Manager | None = None) -> None:
    manager = manager or DEFAULTS[engine]
    if engine == "python":
        _success(Path.cwd(), list(manager.check))
    else:
        with tempfile.TemporaryDirectory() as temp:
            for name in (manager.lock, "package.json"):
                shutil.copyfile(name, Path(temp) / name)
            _success(Path(temp), list(manager.check))
    for file in Path(".github/workflows").glob("*"):
        if file.suffix in {".yml", ".yaml"} and (refs := _unpinned(file.read_text())):
            msg = f"Pin workflow actions to reviewed commit SHAs in {file}: {refs}"
            raise ValueError(msg)


def _stale_lock(engine: str, folder: Path, manager: Manager) -> None:
    if engine == "python":
        file = folder / "pyproject.toml"
        file.write_text('[project]\nname="lock-probe"\nversion="1"\nrequires-python=">=3.12"\n')
        defect = file.read_text().replace('version="1"', 'version="2"')
        if manager.name == "poetry":
            defect = file.read_text() + 'dependencies=["guard-probe==1.0"]\n'
    else:
        file = folder / "package.json"
        file.write_text('{"private":true}')
        defect = '{"private":true,"dependencies":{"guard-probe":"1.0.0"}}'
        if manager.name == "npm":
            package = folder / "guard-probe"
            package.mkdir()
            (package / "package.json").write_text('{"name":"guard-probe","version":"1.0.0"}')
            defect = defect.replace("1.0.0", "file:./guard-probe")
    _success(folder, list(manager.create))
    check = list(manager.check)
    _success(folder, check)
    file.write_text(defect)
    result = _run(folder, check)
    if result.returncode == 0 or manager.stale not in result.stdout + result.stderr:
        msg = f"Expected a stale lock rejection from {check}. {result.stdout}{result.stderr}"
        raise ValueError(msg)
    if _unpinned("- uses: actions/checkout@v4") != ["actions/checkout@v4"]:
        msg = "A mutable action reference passed the pin check."
        raise ValueError(msg)


def _targets(source: str, package: str) -> set[str]:
    targets = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            targets.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                prefix = package.split(".")
                if len(prefix) < node.level:
                    msg = f"Relative import escapes {package}."
                    raise ValueError(msg)
                parent = prefix[: len(prefix) - node.level + 1]
                module = ".".join([*parent, module]).rstrip(".")
            targets.add(module)
            targets.update(module + "." + alias.name for alias in node.names)
    return targets


def _edges(source: str, package: str, entry: str) -> list[str]:
    return sorted(t for t in _targets(source, package) if t == entry or t.startswith(entry + "."))


class BoundaryError(ValueError):
    pass


def _check_imports(source: Path, text: str, entries: tuple[str, ...]) -> None:
    parent = ".".join(source.parent.relative_to("src").parts)
    for entry in entries:
        if edges := _edges(text, parent, entry):
            msg = f"Library source {source} imports the CLI boundary {entry}: {edges}"
            raise BoundaryError(msg)


def _boundary(entry: str, *, negative: bool) -> None:
    package, module = entry.split(".")
    folder = Path("src") / package
    cli = folder / f"{module}.py"
    if not cli.is_file():
        msg = f"Missing CLI boundary {entry}. Review entry points."
        raise ValueError(msg)
    others = [p for p in sorted(folder.rglob("*.py")) if p not in {cli, folder / "__main__.py"}]
    if not others:
        msg = f"No library sources to check against {entry}."
        raise ValueError(msg)
    forbidden = (entry, f"{package}.__main__")
    if not negative:
        for source in others:
            _check_imports(source, source.read_text(encoding="utf-8"), forbidden)
        return
    source = folder / "__init__.py"
    text = source.read_text(encoding="utf-8")
    _check_imports(source, text, forbidden)
    for target, name in ((entry, module), (f"{package}.__main__", "__main__")):
        try:
            _check_imports(source, f"{text}\nfrom . import {name}\n", (target,))
        except BoundaryError:
            continue
        msg = f"Failed to reject a library import of {target}."
        raise ValueError(msg)


def _relative(value: str, root: str) -> Path:
    path = Path(value)
    if ".." in path.parts or path.parts[:1] != (root,) or path.suffix != ".py":
        msg = f"Expected a Python file under {root}/, got {value!r}"
        raise ValueError(msg)
    return path


def _pytest(
    work: Path, case: dict[str, str], *, negative: bool, manager: Manager = DEFAULTS["python"]
) -> None:
    file, _, name = case["test"].partition("::")
    _relative(file, "tests")
    if not re.fullmatch(r"test_\w+", name):
        msg = "Choose one unparameterized pytest case, tests/test_feature.py::test_result."
        raise ValueError(msg)
    result = _run(
        work,
        [
            *manager.prefix,
            "python",
            "-I",
            "-m",
            "pytest",
            "-q",
            case["test"],
            "--junitxml=case.xml",
        ],
    )
    report = work / "case.xml"
    if not report.is_file() or report.is_symlink():
        raise ValueError(result.stderr + result.stdout)
    raw = report.read_bytes()
    if b"<!DOCTYPE" in raw.upper() or b"\0" in raw:
        msg = "Unexpected document type in pytest report."
        raise ValueError(msg)
    cases = ET.fromstring(raw).findall(".//testcase")
    if len(cases) != 1 or cases[0].get("name") != name:
        msg = f"Expected exactly one case named {name}."
        raise ValueError(msg)
    failure = cases[0].find("failure")
    message = "" if failure is None else failure.get("message", "")
    if (
        result.returncode == int(negative)
        and not cases[0].findall("error")
        and not cases[0].findall("skipped")
    ):
        if not negative and failure is None:
            return
        if (
            negative
            and message.startswith(("assert ", "AssertionError"))
            and case["failure"] in message
        ):
            return
    msg = (
        f"Wrong regression outcome for {name}. Expected assertion {case['failure']!r} "
        f"only on the injected defect. {result.stdout}{result.stderr}"
    )
    kind = FailureKind.FAILED_CONTROL
    if negative:
        kind = FailureKind.WRONG_FAILURE if result.returncode else FailureKind.MISSED_DEFECT
    raise CheckError(kind, msg)


def resolve_edit(text: str, case: dict[str, str]) -> dict[str, str]:
    try:
        return fragments.resolve(text, case)
    except ValueError as exc:
        msg = f"Stale probe for {case.get('capability', case.get('test'))}. {exc}"
        raise CheckError(FailureKind.STALE_PROBE, msg) from exc


def _regressions(folder: Path, manager: Manager, *, negative: bool) -> None:
    data = tomllib.loads(Path("verification/regressions.toml").read_text(encoding="utf-8"))
    cases = data.get("case")
    if not isinstance(cases, list) or not cases or set(data) != {"case"}:
        msg = "Provide at least one [[case]] in verification/regressions.toml."
        raise ValueError(msg)
    custom = preparation.custom(Path.cwd(), "python")
    steps = preparation.commands(manager, "python", custom, startup=False)
    for index, original in enumerate(cases):
        case = original
        if (
            not isinstance(case, dict)
            or set(case) != {"source", "test", "current", "defect", "failure"}
            or not all(isinstance(v, str) and v.strip() for v in case.values())
        ):
            msg = "Each case needs source, test, current, defect and failure strings."
            raise ValueError(msg)
        work = folder / str(index)
        if custom:
            work = preparation.regression_copy(work)
        else:
            work.mkdir()
            _fixture(work, manager)
        prepare("python", steps, lambda args, root=work: _success(root, args))
        target = work / _relative(case["source"], "src")
        text = target.read_text(encoding="utf-8") if target.is_file() else ""
        case = resolve_edit(text, case)
        if text.count(case["current"]) != 1 or case["current"] == case["defect"]:
            msg = (
                f"Stale probe for {case['test']}. Expected one unique, nontrivial regression "
                f"edit in {case['source']} for {case['current'][:160]!r}. Refresh current and "
                "defect together in verification/regressions.toml."
            )
            raise CheckError(FailureKind.STALE_PROBE, msg)
        if negative:
            target.write_text(text.replace(case["current"], case["defect"]), encoding="utf-8")
        _pytest(work, case, negative=negative, manager=manager)


def check_local() -> None:
    engine, kind, *entries = json.loads(sys.argv[1])
    manager = DEFAULTS[engine]
    if kind in {"supply", "feedback"} and entries:
        manager = MANAGERS[engine][entries[0]]
    negative = sys.argv[2] == "negative"
    with tempfile.TemporaryDirectory() as directory:
        if kind == "supply":
            if negative:
                _stale_lock(engine, Path(directory), manager)
            else:
                _supply(engine, manager)
        elif kind == "boundaries" and entries:
            for entry in entries:
                _boundary(entry, negative=negative)
        elif kind == "feedback":
            if manager.name == "poetry":
                selected = inspect_project(Path.cwd()).manager(engine)
                if not selected or selected.name != manager.name:
                    msg = "Review the regression runner against the current lock."
                    raise ValueError(msg)
                manager = selected
            _regressions(Path(directory), manager, negative=negative)
        else:
            msg = f"Unknown local verification check {kind}."
            raise ValueError(msg)


def run_local() -> int:
    try:
        check_local()
    except CheckError as exc:
        sys.stderr.write(f"{exc}\n")
        return exc.kind
    return 0
