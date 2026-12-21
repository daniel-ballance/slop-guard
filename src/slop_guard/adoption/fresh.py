"""Run the project's own CI in a fresh checkout and require it to notice broken sources."""

import os
import subprocess
from pathlib import Path

from slop_guard.adoption import preparation
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.inventory import Project, file_at, sources
from slop_guard.adoption.local import CheckError, FailureKind, prepare
from slop_guard.adoption.prepared import checkout, snapshot
from slop_guard.git import git_top_level

KEY = "ci"
DEFAULT_TIMEOUT = 900
MAX_TIMEOUT = 7200
BREAK = "\n)(\n"
BUILDS = {"build", "compile", "tsc", "make", "prepack", "prepare", "generate"}
DETAIL = (
    "Project CI passed in a fresh checkout and rejected broken sources. "
    "Confirm the hosted job runs the same command."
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
        or case.keys() - {"argv", "install", "timeout_s"}
        or not _argv(case.get("argv"))
        or type(timeout) is not int
        or not 0 < timeout <= MAX_TIMEOUT
    ):
        msg = (
            f"Use [{engine}.ci] in {MANIFEST} with argv (the project's own CI command), "
            f"optional install and integer timeout_s up to {MAX_TIMEOUT}."
        )
        raise ValueError(msg)
    if "install" in case:
        _steps(case["install"])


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
    if not isinstance(case, dict) or "install" not in case:
        return []
    extra = [step for step in _steps(case["install"]) if BUILDS.intersection(step)]
    if not extra:
        return []
    msg = (
        f"[{engine}.ci] install runs {extra[0]!r}. Keep install to the frozen dependency "
        "install. A build step there can hide a checkout that fails for a new clone. "
        "Put builds inside the CI command."
    )
    return [msg]


def recipe(project: Project) -> str:
    tables = " or ".join(f"[{engine}.ci]" for engine in project.engines)
    return (
        f"In {MANIFEST} add {tables} with argv set to the command this project already uses "
        'for CI, for example argv = ["yarn", "ci"] or argv = ["pdm", "run", "ci"]. For a '
        "package manager outside the catalogue add install with the frozen dependency "
        "install only. Slop Guard copies the candidate to a fresh checkout without build "
        "output or caches, installs, runs the command, then breaks every production source "
        "and requires a failure. Keep builds inside the CI command so a new clone works. "
        "Resume to bind adoption.ci. No script pair or probe is needed. A custom runner "
        "runs the same sequence itself and reports adoption.ci. See ADOPTION.md."
    )


def execute(
    root: Path, args: list[str], timeout: int, key: str = KEY
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        env=preparation.environment(key),
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )


def installed(root: Path, args: list[str], timeout: int) -> None:
    result = execute(root, args, timeout)
    if result.returncode:
        raise ValueError((result.stdout + result.stderr)[-3000:])


def run(project: Project, engine: str, settings: dict, tip: str) -> None:
    if os.environ.get("SLOP_GUARD_CHALLENGE") == KEY:
        msg = "The declared CI command must not start Slop Guard verification itself."
        raise ValueError(msg)
    top = git_top_level(project.root)
    files = sources(project, engine)
    if top is None or not files:
        msg = "Clean CI needs Git history and production sources. Review source_roots."
        raise ValueError(msg)
    case = settings[KEY]
    timeout = case.get("timeout_s", DEFAULT_TIMEOUT)
    steps = install(project, engine, case)
    with checkout(top, tip, reuse=True) as copy:
        root = copy / project.root.relative_to(top)
        with snapshot(copy, steps) as restored:
            if not restored:
                prepare(engine, steps, lambda args: installed(root, args, timeout))
        control = execute(root, case["argv"], timeout)
        if control.returncode:
            msg = (
                f"Clean CI failed. {case['argv']!r} exited {control.returncode} in a fresh "
                "checkout after only the dependency install. Build output, caches and "
                "ignored files from this working copy are absent there. Make the command "
                "produce what it needs.\n" + (control.stdout + control.stderr)[-3000:]
            )
            raise CheckError(FailureKind.FAILED_CONTROL, msg)
        for name in files:
            with file_at(root, name).open("a", encoding="utf-8") as stream:
                stream.write(BREAK)
        broken = execute(root, case["argv"], timeout)
        if not broken.returncode:
            msg = (
                f"Clean CI accepted broken sources. {case['argv']!r} still passed after a "
                f"syntax error was added to {len(files)} production files. Declare the "
                "command that builds or tests the product."
            )
            raise CheckError(FailureKind.MISSED_DEFECT, msg)
