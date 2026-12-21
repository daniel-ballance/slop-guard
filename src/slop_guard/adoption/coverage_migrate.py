"""Migrate legacy Python pytest coverage suites and reconcile task files conservatively."""

import json
import re
import tomllib
from dataclasses import dataclass

from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.coverage_config import coverage_mode, warn_once
from slop_guard.adoption.coverage_scope import (
    generated_parts,
    has_bare_cov,
    omit_bare_cov,
    python_source_roots,
    same_generated_suite,
    scope_pytest_command,
)
from slop_guard.adoption.inventory import POLICY, Project, read, table
from slop_guard.adoption.taskfiles import merge_tasks

_TOML_STRING = r"""(?:"(?:\\.|[^"\\\n])*+"|'[^'\n]*+')"""
_TOML_STRING_ARRAY = rf"\[(?:\s++|#[^\n]*+|{_TOML_STRING}|,)*+\]"
_NEXT_TABLE_HEADER = r"""(?m)^[ \t]*\[(?:\[)?[^\s"'\]]"""


@dataclass(frozen=True)
class TaskProposal:
    proposed: str
    base_tasks: str
    roots: object = None


def includes_tasks(original: str, proposed: str, *, allow_cov_drift: bool = False) -> bool:
    try:
        actual = tomllib.loads(original)
    except tomllib.TOMLDecodeError:
        return False
    for engine, suite in tomllib.loads(proposed).items():
        section = table(actual.get(engine, {}))
        actual_suite = section.get("suite")
        if actual_suite != suite["suite"] and not (
            allow_cov_drift
            and engine == "python"
            and same_generated_suite(actual_suite, suite["suite"])
        ):
            return False
        commands = table(section.get("checks", {}))
        if any(commands.get(k) != v for k, v in suite["checks"].items()):
            return False
    return True


def _bare_cov_warning(location: str, flags: str) -> str:
    return (
        f"Preserved {location} with bare --cov. Replace --cov with {flags} so subprocess "
        "tests do not record temporary files."
    )


def _omit_cov_warning(location: str) -> str:
    return (
        f"Preserved {location} with bare --cov. Remove bare --cov because pytest addopts "
        "already scopes coverage."
    )


def _drift_warning(command: list[str] | tuple[str, ...], desired: list[str], location: str) -> str:
    flags = " ".join(arg for arg in desired if arg == "--cov" or arg.startswith("--cov="))
    if has_bare_cov(command):
        return _bare_cov_warning(location, flags) if flags else _omit_cov_warning(location)
    target = flags or "no --cov flag"
    return (
        f"Preserved {location} with custom or outdated coverage flags. "
        f"Update it to match {target} if unintended."
    )


def _replace_toml_array(
    text: str, section: str, key: str, old: list[str], new: list[str]
) -> str | None:
    before = tomllib.loads(text)
    section_data = before.get(section)
    if not isinstance(section_data, dict) or section_data.get(key) != old:
        return None
    header_pattern = re.compile(rf"(?m)^[ \t]*\[{re.escape(section)}\][ \t]*(?:#[^\n]*)?$")
    headers = list(header_pattern.finditer(text))
    if len(headers) != 1:
        return None
    body_start = headers[0].end()
    next_header = re.search(_NEXT_TABLE_HEADER, text[body_start:])
    body_end = body_start + next_header.start() if next_header else len(text)
    body = text[body_start:body_end]
    key_pattern = re.compile(rf"(?m)^([ \t]*{re.escape(key)}[ \t]*=[ \t]*){_TOML_STRING_ARRAY}")
    matches = list(key_pattern.finditer(body))
    if len(matches) != 1:
        return None
    match = matches[0]
    replacement = f"{match.group(1)}{json.dumps(new, ensure_ascii=False)}"
    updated = text[: body_start + match.start()] + replacement + text[body_start + match.end() :]
    expected = {**before, section: {**section_data, key: new}}
    return updated if tomllib.loads(updated) == expected else None


def _migration_plan(
    project: Project,
    command: list[str] | tuple[str, ...],
    location: str,
    warnings: list[str],
    roots: object = None,
) -> tuple[list[str] | None, str | None]:
    if (parts := generated_parts(command)) is not None:
        base, middle = parts
        mode = coverage_mode(project, warnings)
        resolved = python_source_roots(project, explicit=roots)
        desired = (
            list(base)
            if mode == "bare"
            else omit_bare_cov(base)
            if mode == "omit"
            else scope_pytest_command(base, resolved)
        )
        if list(command) == desired:
            return None, None
        warning = _drift_warning(command, desired, location)
        unambiguous = middle == ["--cov"] or (
            mode != "scoped" and middle == [f"--cov={root}" for root in resolved]
        )
        return (desired if unambiguous else None), warning
    if not has_bare_cov(command):
        return None, None
    mode = coverage_mode(project, warnings)
    if mode == "bare":
        return None, None
    if mode == "omit":
        return None, _omit_cov_warning(location)
    flags = " ".join(f"--cov={root}" for root in python_source_roots(project, explicit=roots))
    return None, _bare_cov_warning(location, flags)


def migrate_tasks_toml(
    project: Project, original: str, warnings: list[str], roots: object = None
) -> str:
    try:
        parsed = tomllib.loads(original)
    except tomllib.TOMLDecodeError:
        warn_once(warnings, f"Could not parse {TASKS}; preserving bare --cov.")
        return original
    section = parsed.get("python")
    if not isinstance(section, dict):
        return original
    suite = section.get("suite")
    if not isinstance(suite, list) or not all(isinstance(arg, str) for arg in suite):
        return original
    target, warning = _migration_plan(project, suite, f"[python] suite in {TASKS}", warnings, roots)
    if target is not None:
        updated = _replace_toml_array(original, "python", "suite", suite, target)
        if updated is not None:
            return updated
    if warning is not None:
        warn_once(warnings, warning)
    return original


def reconcile_tasks(
    project: Project,
    original: str,
    proposal: TaskProposal,
    warnings: list[str],
) -> tuple[bool, str | None]:
    migrated = (
        migrate_tasks_toml(project, original, warnings, proposal.roots)
        if "python" in project.engines
        else original
    )
    if migrated == proposal.base_tasks and proposal.proposed != migrated:
        return True, proposal.proposed
    if migrated == proposal.proposed or includes_tasks(
        migrated, proposal.proposed, allow_cov_drift=True
    ):
        return True, migrated if migrated != original else None
    ok, merged = merge_tasks(project, migrated, proposal.proposed)
    if not ok:
        return False, None
    return True, merged if merged != original else None


def migrate_existing_tasks(
    project: Project,
    task_runner: list[str],
    contents: dict[str, str],
    warnings: list[str],
    roots: object = None,
) -> None:
    if (
        "python" not in project.engines
        or TASKS not in project.files
        or project.verification["python"].runner != tuple(task_runner)
    ):
        return
    original = read(project.root, TASKS)
    migrated = migrate_tasks_toml(project, original, warnings, roots)
    if migrated != original:
        contents[TASKS] = migrated


def migrate_inline_runner(
    project: Project, content: str, warnings: list[str], roots: object = None
) -> str:
    if "python" not in project.engines:
        return content
    runner = project.verification["python"].runner
    if not runner:
        return content
    table_name = (
        "[python-verification]"
        if project.python_policy == POLICY
        else "[tool.slop-guard-verification]"
    )
    location = f"{table_name} runner in {project.python_policy}"
    target, warning = _migration_plan(project, runner, location, warnings, roots)
    if target is not None and project.python_policy == POLICY:
        updated = _replace_toml_array(
            content, "python-verification", "runner", list(runner), target
        )
        if updated is not None:
            return updated
    if warning is not None:
        warn_once(warnings, warning)
    return content
