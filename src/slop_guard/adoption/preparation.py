"""Prepare a disposable checkout once, before running a control or injecting a defect."""

import os
import shutil
import tomllib
from pathlib import Path

from slop_guard.adoption.adapter import TASKS, prepare_commands
from slop_guard.adoption.inventory import read, table
from slop_guard.adoption.replay import _checkout
from slop_guard.adoption.stacks import DEFAULTS, Manager
from slop_guard.git import git_top_level


def environment(key: str) -> dict[str, str]:
    env = {**os.environ, "SLOP_GUARD_CHALLENGE": key}
    for name in (
        "VIRTUAL_ENV",
        "UV_PROJECT_ENVIRONMENT",
        "PYTHONPATH",
        "PYTHONOPTIMIZE",
        "SLOP_GUARD_EVIDENCE",
        "SLOP_GUARD_PREPARED",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
    ):
        env.pop(name, None)
    env.pop("SLOP_GUARD_TRIALS", None)
    env["POETRY_VIRTUALENVS_IN_PROJECT"] = "true"
    return env


def custom(root: Path, engine: str) -> list[list[str]]:
    return prepare_commands(table(tomllib.loads(read(root, TASKS)).get(engine, {})), engine)


def commands(
    manager: Manager | None, engine: str, argv: list[list[str]], *, startup: bool
) -> list[list[str]]:
    steps = []
    if manager:
        if argv or (engine == "python" and manager.prepare):
            steps.append(list(manager.check))
        if not argv:
            steps.extend(
                list(args) for args in (manager.prepare, manager.sync if startup else ()) if args
            )
    if argv:
        steps.extend(argv)
    return steps


def regression_copy(work: Path) -> Path:
    root = Path.cwd()
    top = git_top_level(root)
    if top is None:
        msg = "Preparing a complete regression checkout requires Git."
        raise ValueError(msg)
    _checkout(top, work)
    return work / root.relative_to(top)


def _fixture(work: Path, manager: Manager = DEFAULTS["python"]) -> None:
    for name in ("src", "tests", "pyproject.toml", manager.lock, "README.md", "conftest.py"):
        source = Path(name)
        if source.is_symlink() or any(p.is_symlink() for p in source.rglob("*")):
            msg = f"Refusing symlinks in the regression fixture: {name}"
            raise ValueError(msg)
        if source.is_dir():
            shutil.copytree(source, work / name, ignore=shutil.ignore_patterns("__pycache__"))
        elif source.is_file():
            shutil.copyfile(source, work / name)
