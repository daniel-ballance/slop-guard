"""Run a declared rule from a pinned scanner in verification or standalone diagnostics."""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Never

from slop_guard.adoption import (
    SCHEMA_VERSION,
    constants,
    fresh,
    guidance,
    renames,
    startup,
    terminal,
    trials,
)
from slop_guard.adoption.challenges import base, challenge
from slop_guard.adoption.contracts import contracts
from slop_guard.adoption.inventory import Project, file_at, inspect_project, read, sources
from slop_guard.adoption.local import CheckError, _run
from slop_guard.adoption.replay import _git
from slop_guard.adoption.rules import MANIFEST, managed, settings_for
from slop_guard.adoption.rules import command as managed_command
from slop_guard.adoption.setup import TASKS
from slop_guard.git import GitTrustError

DESCRIPTION = (
    "Run one declared rule or preview ci sampled constants (diagnostic only, non-receipt)."
)
VERIFICATION_ENV = ("SLOP_GUARD_PLAN", "SLOP_GUARD_EVIDENCE", "SLOP_GUARD_CHALLENGE")
EXPECTED_ARGS = 2
USAGE_ERROR = 2
SUBJECT = re.compile(
    r"(?:build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)"
    r"(?:\([^\s()]+\))?!?: \S.*"
)


class _UsageError(ValueError):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise _UsageError(message)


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
    tasks = tomllib.loads(read(project.root, TASKS))
    engine_tasks = tasks.get(engine)
    checks = engine_tasks.get("checks") if isinstance(engine_tasks, dict) else None
    check_name = "adoption." + name
    if not isinstance(checks, dict) or check_name not in checks:
        msg = (
            f"Missing required check '{check_name}' in {TASKS}. Run guard resume to bind it first."
        )
        raise ValueError(msg)
    command = checks[check_name]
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
        or command == managed_command(engine, key)
        or key in command
    ):
        msg = f"Invalid positive command for {name}."
        raise ValueError(msg)
    challenge(project, engine, name, command, settings)


def _scanner(
    project: Project, engine: str, key: str, settings: dict, *, use_cache: bool = True
) -> bool:
    if key == fresh.KEY and key in settings:
        fresh.run(project, engine, settings, base(project.root), use_cache=use_cache)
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


def _load_settings(project: Project, engine: str) -> dict:
    if MANIFEST not in project.files or engine not in project.engines:
        msg = f"Missing {MANIFEST} or invalid engine. Run guard resume."
        raise ValueError(msg)
    return settings_for(project, engine)


def execute(project: Project, engine: str, key: str, *, use_cache: bool = True) -> None:
    settings = _load_settings(project, engine)
    if key in settings.get("checks", {}):
        _declared(project, key, settings["checks"][key])
    elif key == "terminal" and "terminal" in settings:
        terminal.run(settings["terminal"])
    elif key in managed(settings):
        _builtin(project, engine, key, settings)
    elif _scanner(project, engine, key, settings, use_cache=use_cache):
        return
    elif key == "challenge.static":
        challenge(project, engine, "static", [], settings)
    elif key.startswith("challenge."):
        _challenge(project, engine, key, settings)
    else:
        msg = f"Unknown project rule {key!r}."
        raise ValueError(msg)


def list_constants(project: Project, engine: str) -> dict[str, object]:
    settings = _load_settings(project, engine)
    if fresh.KEY not in settings:
        msg = f"No [{engine}.ci] declared in {MANIFEST}."
        raise ValueError(msg)
    files = sorted(sources(project, engine))
    if not files:
        msg = "No production sources found for constant sampling. Review source_roots."
        raise ValueError(msg)
    selection = constants.select(project.root, files, settings[fresh.KEY])
    entries = []
    for row in selection.chosen:
        line, excerpt = constants.describe(row, selection.texts[row.source])
        entries.append(
            {
                "source": row.source,
                "line": line,
                "old": row.old,
                "to": [new for item, new in selection.changes if item == row],
                "excerpt": excerpt,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "command": "rules",
        "ok": True,
        "engine": engine,
        "key": fresh.KEY,
        "mode": "list",
        "non_receipt": True,
        "total_constants": selection.total,
        "sampled_constants": len(selection.chosen),
        "planned_changes": len(selection.changes),
        "equivalent_changes": selection.waived,
        "constants": entries,
    }


def _render_constants(payload: dict[str, object]) -> str:
    summary = (
        f"{payload['engine']}: {payload['sampled_constants']} constants sampled from "
        f"{payload['total_constants']}; {payload['planned_changes']} planned changes; "
        f"{payload['equivalent_changes']} equivalent changes."
    )
    lines = ["Preview only — no checks executed or receipt produced.", summary, ""]
    entries = payload["constants"]
    if isinstance(entries, list) and entries:
        for item in entries:
            targets = ", ".join(item["to"])
            lines.append(
                f"{item['source']}:{item['line']}  {item['old']} -> {targets}  {item['excerpt']!r}"
            )
    else:
        lines.append("No unwaived constants selected.")
    return "\n".join(lines)


def _parser() -> _Parser:
    parser = _Parser(prog="guard rules", description=DESCRIPTION)
    parser.add_argument("engine", help="Engine name, for example python or ts.")
    parser.add_argument(
        "key",
        help="Rule key, for example challenge.boundaries, contract.live, history or ci.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help=(
            "Preview sampled constants for key 'ci' without executing project code "
            "or producing a receipt."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output (supported with --list only).",
    )
    return parser


def _parse_args(args: list[str]) -> argparse.Namespace | None:
    try:
        parsed = _parser().parse_args(args)
    except SystemExit as exc:
        if type(exc.code) is int and exc.code == 0:
            return None
        raise
    if parsed.list and parsed.key != fresh.KEY:
        msg = "--list is only supported for key 'ci'."
        raise _UsageError(msg)
    if parsed.json and not parsed.list:
        msg = "--json is only supported with --list."
        raise _UsageError(msg)
    return parsed


def _error_code(exc: Exception) -> int:
    if isinstance(exc, CheckError):
        return int(exc.kind)
    return USAGE_ERROR if isinstance(exc, _UsageError) else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    in_verification = any(os.getenv(var) is not None for var in VERIFICATION_ENV)
    if in_verification and (len(args) != EXPECTED_ARGS or any(arg.startswith("-") for arg in args)):
        sys.stderr.write(
            "Slop Guard project rule failed: "
            "Diagnostic flags are not allowed during verification.\n"
        )
        return USAGE_ERROR
    try:
        parsed = _parse_args(args)
        if parsed is None:
            return 0
        project = inspect_project(Path.cwd())
        if parsed.list:
            payload = list_constants(project, parsed.engine)
            output = json.dumps(payload, indent=2) if parsed.json else _render_constants(payload)
            sys.stdout.write(output + "\n")
            return 0
        execute(project, parsed.engine, parsed.key, use_cache=in_verification)
    except (
        GitTrustError,
        KeyError,
        ValueError,
        TypeError,
        OSError,
        subprocess.TimeoutExpired,
    ) as exc:
        if "--json" in args:
            error = json.dumps({"schema_version": SCHEMA_VERSION, "ok": False, "error": str(exc)})
            sys.stdout.write(error + "\n")
        else:
            sys.stderr.write(f"Slop Guard project rule failed: {exc}\n")
        return _error_code(exc)
    return 0
