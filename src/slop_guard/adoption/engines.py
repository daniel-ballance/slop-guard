"""Call each isolated engine via its public JSON interface."""

import json
import os
import subprocess
import sys
from pathlib import Path

from slop_guard.adoption.inventory import Project, table

type Reports = dict[str, dict[str, object]]


def invoke(engine: str, root: Path, command: str, *args: str) -> tuple[int, dict[str, object]]:
    if engine == "python":
        program = [sys.executable, "-I", "-m", "slop_guard.cli"]
    elif (launcher := os.environ.get("SLOP_GUARD_LAUNCHER")) is not None:
        program = [launcher, "ts"]
    else:
        msg = "Use bin/guard for TypeScript to share the pinned scanner revision."
        raise ValueError(msg)
    result = subprocess.run(
        [*program, command, str(root), "--json", *args], stdout=subprocess.PIPE, check=False
    )
    if result.returncode not in (0, 1, 2) or not result.stdout:
        msg = f"{engine} {command} could not start. Check the pinned installation and toolchain."
        raise ValueError(msg)
    return result.returncode, table(json.loads(result.stdout))


def run(
    project: Project, command: str, *args: str, receipts: Path | None = None
) -> tuple[int, Reports]:
    if not project.engines:
        msg = "No Python or TypeScript project detected."
        raise ValueError(msg)
    if receipts is not None and (
        not receipts.is_dir() or receipts.resolve().is_relative_to(project.root)
    ):
        msg = "Choose an existing receipt directory outside the project."
        raise ValueError(msg)
    status = 0
    reports = {}
    for engine in project.engines:
        options = list(args)
        if receipts is not None:
            options.extend(["--receipt", str(receipts.absolute() / f"{engine}.json")])
        code, reports[engine] = invoke(engine, project.root, command, *options)
        status = max(status, code)
    return status, reports


def run_profile(
    project: Project, engine: str, command: str, flags: list[str], folder: Path | None
) -> tuple[int, dict[str, object]]:
    extra = ["--profile", "nightly"]
    if folder is not None:
        extra.extend(["--receipt", str(folder.absolute() / f"{engine}-nightly.json")])
    return invoke(engine, project.root, command, *flags, *extra)
