"""Run the project's own CI in a fresh checkout and require it to notice broken sources."""

import contextlib
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from slop_guard.adoption import constants, preparation, workers
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.inventory import Project, file_at, sources
from slop_guard.adoption.local import CheckError, FailureKind, prepare
from slop_guard.adoption.prepared import checkout, record, remember, remembered, snapshot
from slop_guard.git import git_top_level

KEY = "ci"
DEFAULT_TIMEOUT = 900
MAX_TIMEOUT = 7200
BREAK = "\n)(\n"
REVISION = 3
SLACK = 30
FACTOR = 10
REUSED = "Reused for identical files. "
BUILDS = {"build", "compile", "tsc", "make", "prepack", "prepare", "generate"}
DETAIL = (
    "Project CI passed in a fresh checkout and rejected broken sources and sampled "
    "constants moved up and down. Confirm the hosted job runs the same command."
)


def _argv(value: object) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(arg, str) and arg.strip() and "\0" not in arg for arg in value)
    )


def _steps(value: object) -> list[list[str]]:
    rows = [value] if _argv(value) else value
    if isinstance(rows, list) and rows and all(_argv(step) for step in rows):
        return [[str(arg) for arg in step] for step in rows]
    msg = "Use ci.install with one argument array or a list of argument arrays."
    raise ValueError(msg)


def validate(settings: dict, engine: str) -> None:
    if KEY not in settings:
        return
    case = settings[KEY]
    timeout = case.get("timeout_s", DEFAULT_TIMEOUT) if isinstance(case, dict) else 0
    if (
        not isinstance(case, dict)
        or case.keys() - {"argv", "install", "timeout_s", workers.KEY, constants.KEY}
        or not _argv(case.get("argv"))
        or type(timeout) is not int
        or not 0 < timeout <= MAX_TIMEOUT
        or not workers.valid(case.get(workers.KEY, 1))
    ):
        msg = (
            f"Use [{engine}.ci] in {MANIFEST} with argv (the project's own CI command), "
            f"optional install, integer timeout_s up to {MAX_TIMEOUT} and integer "
            f"{workers.KEY} up to {workers.MAX}."
        )
        raise ValueError(msg)
    if "install" in case:
        _steps(case["install"])
    constants.validate(case, engine)


def install(project: Project, engine: str, case: dict) -> list[list[str]]:
    manager = project.manager(engine)
    known = manager if manager and manager.lock in project.files else None
    explicit = _steps(case["install"]) if "install" in case else []
    if known is None and not explicit:
        msg = (
            f"Add install to [{engine}.ci] in {MANIFEST}. Use the frozen dependency install "
            "a new clone needs, without build steps."
        )
        raise ValueError(msg)
    return preparation.commands(known, engine, explicit, startup=True)


def advice(settings: dict, engine: str) -> list[str]:
    case = settings.get(KEY)
    if not isinstance(case, dict):
        return []
    notes = []
    if waived := case.get(constants.KEY):
        notes.append(
            f"[{engine}.ci] declares {len(waived)} constants equivalent. Confirm no "
            "behaviour depends on each and prefer a test."
        )
    steps = _steps(case["install"]) if "install" in case else []
    extra = [step for step in steps if BUILDS.intersection(step)]
    if extra:
        notes.append(
            f"[{engine}.ci] install runs {extra[0]!r}. Keep install to the frozen dependency "
            "install. A build step there can hide a checkout that fails for a new clone. "
            "Put builds inside the CI command."
        )
    return notes


def recipe(project: Project) -> str:
    tables = " or ".join(f"[{engine}.ci]" for engine in project.engines)
    return (
        f"In {MANIFEST} add {tables} with argv set to the command this project already uses "
        'for CI, for example argv = ["yarn", "ci"] or argv = ["pdm", "run", "ci"]. For a '
        "package manager outside the catalogue add install with the frozen dependency "
        "install only. Slop Guard copies the candidate to a fresh checkout without build "
        "output or caches, installs, runs the command, then breaks every production source "
        "and requires a failure. It then raises and lowers sampled production numbers by "
        "one, one change at a time, and requires a failure for each. Test every pricing or "
        "limit constant on both sides of the value where it changes a result. Keep builds "
        "inside the CI command so a new clone works. "
        "Resume to bind adoption.ci. No script pair or probe is needed. A custom runner "
        "runs the same sequence itself and reports adoption.ci. See ADOPTION.md."
    )


def execute(
    root: Path, args: list[str], timeout: int, key: str = KEY
) -> subprocess.CompletedProcess[str]:
    with subprocess.Popen(
        args,
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=preparation.environment(key),
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            raise
    return subprocess.CompletedProcess(args, process.returncode, out, err)


def installed(root: Path, args: list[str], timeout: int) -> None:
    result = execute(root, args, timeout)
    if result.returncode:
        raise ValueError((result.stdout + result.stderr)[-3000:])


def _passes(root: Path, case: dict, timeout: int) -> bool:
    try:
        return execute(root, case["argv"], timeout).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def _failure(
    local: Path, case: dict, timeout: int, control: subprocess.CompletedProcess[str]
) -> CheckError:
    output = (control.stdout + control.stderr)[-3000:]
    start = f"{case['argv']!r} exited {control.returncode} in a fresh checkout"
    if _passes(local, case, timeout):
        msg = (
            f"Clean CI failed. {start} after only the dependency install, yet passes in "
            "this prepared copy, where earlier steps have run. Build output, caches and "
            "ignored files they left are absent in a new clone. Make the command produce "
            "what it needs.\n" + output
        )
        return CheckError(FailureKind.FAILED_CONTROL, msg)
    msg = (
        f"Project CI failed. {start} and again in this prepared copy. Fix what the "
        "command reports below. If it passes in your working copy, it depends on build "
        "output or ignored files that a new clone lacks.\n" + output
    )
    return CheckError(FailureKind.CI_FAILED, msg)


def _trial(roots: list[Path], engine: str, files: list[str], case: dict, limit: int) -> str:
    root = roots[0]
    originals = {name: file_at(root, name).read_bytes() for name in files}
    for name in files:
        with file_at(root, name).open("a", encoding="utf-8") as stream:
            stream.write(BREAK)
    if _passes(root, case, limit):
        msg = (
            f"Clean CI accepted broken sources. {case['argv']!r} still passed after a "
            f"syntax error was added to {len(files)} production files. Declare the "
            "command that builds or tests the product."
        )
        raise CheckError(FailureKind.MISSED_DEFECT, msg)
    for name, content in originals.items():
        file_at(root, name).write_bytes(content)
    return constants.run(roots, engine, files, case, lambda copy: not _passes(copy, case, limit))


def run(project: Project, engine: str, settings: dict, tip: str, *, use_cache: bool = True) -> None:
    if os.environ.get("SLOP_GUARD_CHALLENGE") == KEY:
        msg = "The declared CI command must not start Slop Guard verification itself."
        raise ValueError(msg)
    top = git_top_level(project.root)
    files = sorted(sources(project, engine))
    if top is None or not files:
        msg = "Clean CI needs Git history and production sources. Review source_roots."
        raise ValueError(msg)
    case = settings[KEY]
    timeout = case.get("timeout_s", DEFAULT_TIMEOUT)
    steps = install(project, engine, case)
    with checkout(top, tip, reuse=True) as copy:
        root = copy / project.root.relative_to(top)
        note = record(copy, [REVISION, engine, case, steps, files]) if use_cache else None
        with snapshot(copy, steps) as restored:
            if not restored:
                prepare(engine, steps, lambda args: installed(root, args, timeout))
        start = time.monotonic()
        control = execute(root, case["argv"], timeout)
        if control.returncode:
            raise _failure(project.root, case, timeout, control)
        if summary := remembered(note):
            sys.stdout.write(REUSED + summary)
            return
        limit = min(timeout, SLACK + FACTOR * math.ceil(time.monotonic() - start))
        source = workers.Source(top, tip, project.root.relative_to(top), engine)

        def ready(other: Path) -> None:
            for args in steps:
                installed(other, args, timeout)

        with workers.spares(
            source, root, workers.jobs(case), ready, lambda other: _passes(other, case, limit)
        ) as extra:
            remember(note, _trial([root, *extra], engine, files, case, limit))
