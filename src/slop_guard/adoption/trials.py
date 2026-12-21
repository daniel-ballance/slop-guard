"""Try project-authored check scripts against disabled checks and a neutral rename."""

import re
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from slop_guard.adoption import fresh, preparation, scripts
from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.inventory import Project, file_at, read, table
from slop_guard.adoption.local import CheckError, FailureKind, prepare
from slop_guard.adoption.prepared import checkout, snapshot
from slop_guard.git import git_top_level

KEY = "scripts"
TIMEOUT = 600
MAX_SINGLE = 3


@dataclass(frozen=True)
class Pair:
    key: str
    positive: list[str]
    negative: list[str]


def _command(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(a, str) for a in value)


def checks_for(project: Project, engine: str) -> dict:
    tasks = tomllib.loads(read(project.root, TASKS))
    return table(table(tasks.get(engine, {})).get("checks", {}))


def pairs(project: Project, checks: dict) -> list[Pair]:
    found = []
    for name, bad in sorted(checks.items()):
        good = checks.get(name.removesuffix(".negative"))
        if (
            name.startswith("adoption.")
            and name.endswith(".negative")
            and isinstance(good, list)
            and isinstance(bad, list)
            and _command(good)
            and _command(bad)
            and not scripts.GENERATED.intersection(bad)
            and scripts.files(project, bad)
        ):
            key = name.removeprefix("adoption.").removesuffix(".negative")
            found.append(Pair(key, [str(a) for a in good], [str(a) for a in bad]))
    return found


def applicable(project: Project, engine: str, checks: dict) -> bool:
    return bool(pairs(project, checks) or scripts.findings(project, engine, checks))


def _run(root: Path, args: list[str]) -> int:
    try:
        return fresh.execute(root, args, TIMEOUT, KEY).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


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
        return _run(root, pair.negative) == 0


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
        passed = _run(root, pair.negative) == 0
    finally:
        for name, content in originals.items():
            file_at(root, name).write_bytes(content)
    if not passed:
        return ""
    return (
        f"adoption.{pair.key}.negative ({own}) still passes when "
        f"{', '.join(sorted(disabled))} does nothing."
    )


def _negatives(project: Project, root: Path, found: list[Pair], checks: dict) -> None:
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


def _affected(project: Project, checks: dict, quoted: list[scripts.Quote]) -> dict[str, list[str]]:
    flagged = {row.script for row in quoted}
    result = {}
    for name, argv in sorted(checks.items()):
        if not _command(argv) or scripts.GENERATED.intersection(argv):
            continue
        named = scripts.files(project, argv)
        texts = [scripts.text_of(project, item) for item in named]
        if flagged.intersection(named) or any(
            scripts.mentions(text, script) for text in texts for script in flagged
        ):
            result[name] = list(argv)
    return result


def _renamed(text: str, names: set[str], engine: str) -> str | None:
    for name in sorted(names):
        updated = name + ("_renamed" if engine == "python" else "Renamed")
        if re.search(rf"(?<![\w$]){re.escape(updated)}(?![\w$])", text):
            return None
        text = re.sub(rf"(?<![\w$.]){re.escape(name)}(?![\w$])", updated, text)
    return text


def _attempt(
    root: Path, engine: str, case: dict, edits: dict[str, set[str]], affected: dict
) -> list[str] | None:
    originals = {name: file_at(root, name).read_text(encoding="utf-8") for name in edits}
    try:
        for name, names in edits.items():
            updated = _renamed(originals[name], names, engine)
            if updated is None or updated == originals[name]:
                return None
            file_at(root, name).write_text(updated, encoding="utf-8")
        timeout = case.get("timeout_s", fresh.DEFAULT_TIMEOUT)
        if fresh.execute(root, case["argv"], timeout, KEY).returncode:
            return None
        return [name for name, argv in affected.items() if _run(root, argv)]
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        for name, content in originals.items():
            file_at(root, name).write_text(content, encoding="utf-8")


def _renames(
    root: Path, engine: str, case: dict, quoted: list[scripts.Quote], affected: dict
) -> None:
    edits: dict[str, set[str]] = {}
    for row in quoted:
        edits.setdefault(row.source, set()).add(row.name)
    single = [{src: {name}} for src, names in sorted(edits.items()) for name in sorted(names)]
    conclusive = False
    for trial in [edits, *single[:MAX_SINGLE]]:
        failed = _attempt(root, engine, case, trial, affected)
        if failed is None:
            continue
        conclusive = True
        broken = [name for name in failed if not _run(root, affected[name])]
        if broken:
            names = sorted({name for group in trial.values() for name in group})
            example = next(row for row in quoted if row.name in names)
            msg = (
                f"Brittle check {', '.join(broken)}. After renaming local {names} in "
                f"{', '.join(sorted(trial))} the project's CI still passed in a disposable "
                f"copy, but these checks failed. {example.script} quotes {example.literal!r}. "
                "Match the expression without the local name, capture the name with a "
                f"pattern, or declare the edit as a probe with {{{{id}}}} in {MANIFEST}. "
                "Compare the file text before and after each edit."
            )
            raise CheckError(FailureKind.BRITTLE_CHECK, msg)
        if trial is edits:
            break
    if not conclusive:
        sys.stdout.write("Rename trial inconclusive. CI did not pass after a neutral rename.\n")


def run(project: Project, engine: str, settings: dict, tip: str) -> None:
    checks = checks_for(project, engine)
    found = pairs(project, checks)
    quoted = scripts.findings(project, engine, checks)
    case = settings.get(fresh.KEY)
    affected = _affected(project, checks, quoted) if isinstance(case, dict) else {}
    top = git_top_level(project.root)
    if not found and not affected:
        return
    if top is None:
        msg = "Script trials require Git history."
        raise ValueError(msg)
    manager = project.manager(engine)
    steps = preparation.commands(
        manager if manager and manager.lock in project.files else None,
        engine,
        preparation.custom(project.root, engine),
        startup=False,
    )
    with checkout(top, tip, reuse=True) as copy:
        root = copy / project.root.relative_to(top)
        with snapshot(copy, steps) as restored:
            if not restored:
                prepare(engine, steps, lambda args: fresh.installed(root, args, TIMEOUT))
        _negatives(project, root, found, checks)
        if affected and isinstance(case, dict):
            _renames(root, engine, case, quoted, affected)
