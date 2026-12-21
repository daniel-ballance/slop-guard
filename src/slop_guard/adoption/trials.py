"""Require negative scripts to depend on their positive checks before crediting a pair."""

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from slop_guard.adoption import fresh, scripts
from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.engines import Reports
from slop_guard.adoption.interfaces import _reported
from slop_guard.adoption.inventory import Project, file_at
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.adoption.rules import command, settings_for
from slop_guard.adoption.scripts import checks_for

KEY = "scripts"
NAME = "challenge." + KEY
TIMEOUT = 600
OUTPUT = 3000


@dataclass(frozen=True)
class Pair:
    key: str
    positive: list[str]
    negative: list[str]


def valid(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(a, str) for a in value)


def pairs(project: Project, checks: dict) -> list[Pair]:
    found = []
    for name, bad in sorted(checks.items()):
        good = checks.get(name.removesuffix(".negative"))
        if (
            name.startswith("adoption.")
            and name.endswith(".negative")
            and isinstance(good, list)
            and isinstance(bad, list)
            and valid(good)
            and valid(bad)
            and not scripts.GENERATED.intersection(bad)
            and scripts.files(project, bad)
        ):
            key = name.removeprefix("adoption.").removesuffix(".negative")
            found.append(Pair(key, [str(a) for a in good], [str(a) for a in bad]))
    return found


def _named(project: Project, engine: str) -> list[scripts.Named]:
    return scripts.named(project, engine, settings_for(project, engine).get("probe", []))


def bind(project: Project, engine: str, commands: dict, existing: dict) -> None:
    checks = {**existing, **commands}
    if (
        pairs(project, checks)
        or scripts.findings(project, engine, checks)
        or _named(project, engine)
    ):
        commands[NAME] = command(engine, NAME)


def untried(project: Project, reports: Reports) -> set[str]:
    missing = set()
    for engine in project.engines if TASKS in project.files else ():
        checks = checks_for(project, engine)
        areas = project.verification[engine].areas
        required = any(NAME in a.checks for a in areas if "." in a.paths)
        ran = checks.get(NAME) == command(engine, NAME) and _reported(reports.get(engine, {}), NAME)
        if not (required and ran):
            missing.update(pair.key for pair in pairs(project, checks))
            missing.update(row.key for row in _named(project, engine))
    return missing


def passes(root: Path, args: list[str]) -> bool:
    try:
        return fresh.execute(root, args, TIMEOUT, KEY).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _outcome(root: Path, args: list[str]) -> tuple[int, str]:
    try:
        result = fresh.execute(root, args, TIMEOUT, KEY)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return result.returncode, (result.stdout + result.stderr)[-OUTPUT:]


def clean(root: Path, found: list[Pair]) -> None:
    """Run every paired script where a new clone would, before testing its negative."""
    for pair in found:
        for name, args in (("", pair.positive), (".negative", pair.negative)):
            code, output = _outcome(root, args)
            if code:
                msg = (
                    f"Project check fails in a clean checkout. adoption.{pair.key}{name} "
                    f"{args!r} exited {code} in a fresh copy after only the dependency install "
                    "and [prepare] steps. A check that passes in your working copy and fails "
                    "here reads build output, caches or ignored files a new clone lacks. Build "
                    f"what it needs inside the command or in [prepare] in {TASKS}, or declare "
                    f"the check and a probe in {MANIFEST}.\n{output}"
                )
                raise CheckError(FailureKind.FAILED_CONTROL, msg)


def _disabled(project: Project, pair: Pair, checks: dict) -> set[str]:
    own = set(scripts.files(project, pair.negative))
    skipped = scripts.production(project) | own | scripts.GENERATED
    grown = {
        name
        for name in scripts.files(project, pair.positive)
        if name not in skipped and PurePosixPath(name).suffix in scripts.CODE
    }
    pool = [name for name in scripts.candidates(project, checks) if name not in own]
    changed = bool(grown)
    while changed:
        changed = False
        texts = [scripts.text_of(project, name) for name in sorted(grown)]
        for name in pool:
            if name not in grown and any(scripts.mentions(text, name) for text in texts):
                grown.add(name)
                changed = True
    return grown


def _isolated(project: Project, pair: Pair) -> bool:
    with tempfile.TemporaryDirectory(prefix="guard-isolated-") as folder:
        root = Path(folder).resolve()
        for name in scripts.files(project, pair.negative):
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(file_at(project.root, name).read_bytes())
        return passes(root, pair.negative)


def _negative(project: Project, root: Path, pair: Pair, checks: dict) -> str:
    disabled = _disabled(project, pair, checks)
    own = ", ".join(scripts.files(project, pair.negative))
    if not disabled:
        if not _isolated(project, pair):
            return ""
        return (
            f"adoption.{pair.key}.negative ({own}) still passes in an empty directory "
            "without the project. It asserts its own constants."
        )
    originals = {name: file_at(root, name).read_bytes() for name in sorted(disabled)}
    try:
        for name in originals:
            file_at(root, name).write_bytes(b"")
        passed = passes(root, pair.negative)
    finally:
        for name, content in originals.items():
            file_at(root, name).write_bytes(content)
    if not passed:
        return ""
    return (
        f"adoption.{pair.key}.negative ({own}) still passes when "
        f"{', '.join(sorted(disabled))} does nothing."
    )


def negatives(project: Project, root: Path, found: list[Pair], checks: dict) -> None:
    problems = [note for pair in found if (note := _negative(project, root, pair, checks))]
    if problems:
        msg = (
            "Disconnected negative check. "
            + " ".join(problems)
            + " A negative must fail once the real comparison is removed. Import the positive "
            "check's function or run its command against the defective fixture. Or replace "
            f"the pair with a declared check and probe in {MANIFEST}."
        )
        raise CheckError(FailureKind.DISCONNECTED_NEGATIVE, msg)
