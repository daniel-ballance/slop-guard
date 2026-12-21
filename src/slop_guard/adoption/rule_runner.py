"""Run a declared rule from a pinned scanner in the project verification job only."""

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from slop_guard.adoption import fresh, guidance, renames, startup, terminal, trials
from slop_guard.adoption.challenges import base, challenge
from slop_guard.adoption.contracts import contracts
from slop_guard.adoption.inventory import Project, file_at, inspect_project, read, sources
from slop_guard.adoption.local import CheckError, _run
from slop_guard.adoption.replay import _git
from slop_guard.adoption.rules import MANIFEST, managed, settings_for
from slop_guard.adoption.rules import command as managed_command
from slop_guard.adoption.setup import TASKS
from slop_guard.git import GitTrustError

SUBJECT = re.compile(
    r"(?:build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)"
    r"(?:\([^\s()]+\))?!?: \S.*"
)


def history(root: Path, mode: str) -> None:
    flags = ["-1"] if mode == "conventional-title" else []
    raw = _git(root, "log", "--format=%s%x00", "--no-merges", *flags, base(root) + "..HEAD")
    for item in raw.split(b"\0")[:-1]:
        subject = item.decode().lstrip("\n")
        if not SUBJECT.fullmatch(subject):
            msg = f"Expected Conventional Commit like 'fix(cli): explain errors', got {subject!r}"
            raise ValueError(msg)


def duplicates(project: Project, engine: str, size: int) -> None:
    files = sources(project, engine)
    if not files:
        msg = "No sources found for the duplicate check. Review source_roots."
        raise ValueError(msg)
    seen = {}
    for path in files:
        lines = file_at(project.root, path).read_text(encoding="utf-8").splitlines()
        normalized = [
            (i, line.strip())
            for i, line in enumerate(lines, 1)
            if line.strip() and not line.strip().startswith(("import ", "from "))
        ]
        for index in range(len(normalized) - size + 1):
            block = tuple(text for _, text in normalized[index : index + size])
            previous = seen.setdefault(block, (path, normalized[index][0]))
            if previous[0] != path or normalized[index][0] >= previous[1] + size:
                msg = (
                    f"Duplicate {size}-line block in {path}:{normalized[index][0]} "
                    f"and {previous[0]}:{previous[1]}. Extract a shared implementation."
                )
                raise ValueError(msg)


def _declared(project: Project, key: str, args: list[str]) -> None:
    result = _run(project.root, args)
    if result.returncode:
        raise ValueError(result.stderr + result.stdout)
    if os.getenv("SLOP_GUARD_CHALLENGE") == key:
        sys.stderr.write(result.stderr + result.stdout)


def _builtin(project: Project, engine: str, key: str, settings: dict) -> None:
    if key == "performance":
        startup.measure(project.root, startup.cases(settings)[0])
    elif key == "instructions":
        guidance.instructions(project.root, settings[key])
    else:
        for rule in settings["imports"]:
            if rule["capability"] == key:
                guidance.imports(project, sources(project, engine), rule)


def _challenge(project: Project, engine: str, key: str, settings: dict) -> None:
    name = key.removeprefix("challenge.")
    checks = tomllib.loads(read(project.root, TASKS))[engine]["checks"]
    command = checks["adoption." + name]
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(arg, str) for arg in command)
        or (
            (
                name in settings.get("checks", {})
                or name in managed(settings)
                or (name == "terminal" and "terminal" in settings)
            )
            and command != managed_command(engine, name)
        )
        or command == sys.argv[1:]
        or key in command
    ):
        msg = f"Invalid positive command for {name}."
        raise ValueError(msg)
    challenge(project, engine, name, command, settings)


def _scanner(project: Project, engine: str, key: str, settings: dict) -> bool:
    if key == fresh.KEY and key in settings:
        fresh.run(project, engine, settings, base(project.root))
    elif key == "challenge." + trials.KEY:
        renames.run(project, engine, settings, base(project.root))
    elif key == "history":
        history(project.root, settings.get("history", "conventional"))
    elif key == "duplication":
        duplicates(project, engine, settings.get("duplicate_lines", 8))
    elif key in ("contract.live", "contract.library"):
        contracts(project, settings, key)
    else:
        return False
    return True


def execute(project: Project, engine: str, key: str) -> None:
    if MANIFEST not in project.files or engine not in project.engines:
        msg = f"Missing {MANIFEST} or invalid engine. Run guard resume."
        raise ValueError(msg)
    settings = settings_for(project, engine)
    if key in settings.get("checks", {}):
        _declared(project, key, settings["checks"][key])
    elif key == "terminal" and "terminal" in settings:
        terminal.run(settings["terminal"])
    elif key in managed(settings):
        _builtin(project, engine, key, settings)
    elif _scanner(project, engine, key, settings):
        return
    elif key == "challenge.static" and engine == "python":
        challenge(project, engine, "static", [], settings)
    elif key.startswith("challenge."):
        _challenge(project, engine, key, settings)
    else:
        msg = f"Unknown project rule {key!r}."
        raise ValueError(msg)


def main() -> int:
    try:
        engine, key = sys.argv[1:]
        execute(inspect_project(Path.cwd()), engine, key)
    except (
        GitTrustError,
        KeyError,
        ValueError,
        TypeError,
        OSError,
        subprocess.TimeoutExpired,
    ) as exc:
        sys.stderr.write(f"Slop Guard project rule failed: {exc}\n")
        return exc.kind if isinstance(exc, CheckError) else 1
    return 0
