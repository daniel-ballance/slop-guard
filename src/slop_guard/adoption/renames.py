"""Rename quoted locals in a disposable copy and require scripts and probes to survive."""

import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from slop_guard.adoption import fragments, fresh, preparation, scripts, trials
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.challenges import Trial
from slop_guard.adoption.inventory import Project, file_at
from slop_guard.adoption.local import CheckError, FailureKind, prepare
from slop_guard.adoption.prepared import checkout, snapshot
from slop_guard.git import git_top_level

MAX_SINGLE = 3
MAX_NOTE = 300
Check = Callable[[], str]
Explain = Callable[[dict[str, str], list[str], list[str]], str]


@dataclass(frozen=True)
class Copy:
    root: Path
    engine: str
    case: dict


def _affected(project: Project, checks: dict, quoted: list[scripts.Quote]) -> dict[str, list[str]]:
    flagged = {row.script for row in quoted}
    result = {}
    for name, argv in sorted(checks.items()):
        if not trials.valid(argv) or scripts.GENERATED.intersection(argv):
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
    copy: Copy, edits: dict[str, set[str]], checks: dict[str, Check]
) -> dict[str, str] | None:
    root, case = copy.root, copy.case
    originals = {name: file_at(root, name).read_text(encoding="utf-8") for name in edits}
    try:
        for name, names in edits.items():
            updated = _renamed(originals[name], names, copy.engine)
            if updated is None or updated == originals[name]:
                return None
            file_at(root, name).write_text(updated, encoding="utf-8")
        timeout = case.get("timeout_s", fresh.DEFAULT_TIMEOUT)
        if fresh.execute(root, case["argv"], timeout, trials.KEY).returncode:
            return None
        return {name: note for name, check in checks.items() if (note := check())}
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        for name, content in originals.items():
            file_at(root, name).write_text(content, encoding="utf-8")


def _trial(
    copy: Copy, edits: dict[str, set[str]], checks: dict[str, Check], explain: Explain
) -> None:
    single = [{src: {name}} for src, names in sorted(edits.items()) for name in sorted(names)]
    conclusive = False
    for trial in [edits, *single[:MAX_SINGLE]]:
        failed = _attempt(copy, trial, checks)
        if failed is None:
            continue
        conclusive = True
        broken = {name: note for name, note in failed.items() if not checks[name]()}
        if broken:
            names = sorted({name for group in trial.values() for name in group})
            raise CheckError(FailureKind.BRITTLE_CHECK, explain(broken, names, sorted(trial)))
        if trial is edits:
            break
    if not conclusive:
        sys.stdout.write("Rename trial inconclusive. CI did not pass after a neutral rename.\n")


def _scripts(copy: Copy, quoted: list[scripts.Quote], affected: dict) -> None:
    edits: dict[str, set[str]] = {}
    for row in quoted:
        edits.setdefault(row.source, set()).add(row.name)

    def explain(broken: dict[str, str], names: list[str], files: list[str]) -> str:
        example = next(row for row in quoted if row.name in names)
        return (
            f"Brittle check {', '.join(broken)}. After renaming local {names} in "
            f"{', '.join(files)} the project's CI still passed in a disposable copy, "
            f"but these checks failed. {example.script} quotes {example.literal!r}. "
            "Match the expression without the local name, capture the name with a "
            f"pattern, or declare the edit as a probe with {{{{id}}}} in {MANIFEST}. "
            "Compare the file text before and after each edit."
        )

    def script(argv: list[str]) -> Check:
        return lambda: "" if trials.passes(copy.root, argv) else "failed"

    checks = {name: script(argv) for name, argv in affected.items()}
    _trial(copy, edits, checks, explain)


def _probe(project: Project, copy: Copy, probe: dict, command: list[str]) -> Check:
    def check() -> str:
        try:
            Trial(copy.root, copy.engine, probe["capability"], command).edit(project, probe)
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:MAX_NOTE]
        return ""

    return check


def _probes(project: Project, copy: Copy, probes: list[dict], named: list[scripts.Named]) -> None:
    positive = scripts.checks_for(project, copy.engine)
    edits: dict[str, set[str]] = {}
    checks: dict[str, Check] = {}
    labels: dict[str, scripts.Named] = {}
    for row in named:
        command = positive.get("adoption." + row.key)
        if not trials.valid(command) or not isinstance(command, list):
            continue
        label = f"{row.key} (probe {row.index + 1})"
        edits.setdefault(row.source, set()).add(row.name)
        labels.setdefault(label, row)
        args = [str(arg) for arg in command]
        checks.setdefault(label, _probe(project, copy, probes[row.index], args))

    def explain(broken: dict[str, str], names: list[str], files: list[str]) -> str:
        label, note = next(iter(broken.items()))
        first = labels[label]
        used = sorted({(r.field, r.name) for r in named if r.index == first.index})
        places = ", ".join(f"{field} names {name!r}" for field, name in used)
        text = scripts.text_of(project, first.source)
        hint = fragments.advice(text, probes[first.index], MANIFEST)
        return (
            f"Brittle probe {', '.join(broken)}. After renaming local {names} in "
            f"{', '.join(files)} the project's CI still passed in a disposable copy, "
            f"but the probe stopped working. {note.rstrip('.')}. In {MANIFEST} its {places}. "
            "Capture one name with {{id}} in current, shorten current to text without "
            "local names and keep other locals out of defect and slow." + (" " + hint) * bool(hint)
        )

    if checks:
        _trial(copy, edits, checks, explain)


def run(project: Project, engine: str, settings: dict, tip: str) -> None:
    checks = scripts.checks_for(project, engine)
    found = trials.pairs(project, checks)
    declared = isinstance(settings.get(fresh.KEY), dict)
    quoted = scripts.findings(project, engine, checks) if declared else []
    affected = _affected(project, checks, quoted)
    named = scripts.named(project, engine, settings.get("probe", [])) if declared else []
    top = git_top_level(project.root)
    if not found and not affected and not named:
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
                prepare(engine, steps, lambda args: fresh.installed(root, args, trials.TIMEOUT))
        trials.clean(root, found)
        trials.negatives(project, root, found, checks)
        target = Copy(root, engine, settings.get(fresh.KEY, {}))
        if affected:
            _scripts(target, quoted, affected)
        if named:
            _probes(project, target, settings["probe"], named)
