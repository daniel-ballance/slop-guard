"""Scope Python pytest coverage commands to repository roots and migrate legacy runners."""

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.coverage_config import coverage_mode, warn_once
from slop_guard.adoption.inventory import POLICY, Project, read, table
from slop_guard.adoption.stacks import MANAGERS, SUITES
from slop_guard.defaults import DEFAULT_EXCLUDE_PATHS
from slop_guard.discovery import detect_source_roots, norm_rel

_GENERATED_SHAPES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = tuple(
    (full[: full.index("--cov")], full[full.index("--cov") + 1 :])
    for manager in MANAGERS["python"].values()
    for suite in SUITES["python"]
    if (full := (*manager.prefix, *suite.command))
)

_TOML_STRING = r"""(?:"(?:\\.|[^"\\\n])*+"|'[^'\n]*+')"""
_TOML_STRING_ARRAY = rf"\[(?:\s++|#[^\n]*+|{_TOML_STRING}|,)*+\]"
_NEXT_TABLE_HEADER = r"""(?m)^[ \t]*\[(?:\[)?[^\s"'\]]"""


@dataclass(frozen=True)
class TaskProposal:
    proposed: str
    base_tasks: str
    roots: object = None


def _normalize_one(item: object) -> str:
    if not isinstance(item, str):
        msg = "Expected each source root to be a string."
        raise TypeError(msg)
    if "\0" in item or "{" in item or "}" in item:
        msg = f"Invalid character in source root: {item!r}"
        raise ValueError(msg)
    stripped = item.strip()
    if not stripped or stripped.startswith("-") or PureWindowsPath(stripped).drive:
        msg = f"Expected a relative source root path: {item!r}"
        raise ValueError(msg)
    path = Path(stripped.replace("\\", "/"))
    if path.anchor or ".." in path.parts:
        msg = f"Expected a repository-relative source root without traversal: {item!r}"
        raise ValueError(msg)
    norm = path.as_posix()
    if norm.startswith("-"):
        msg = f"Source root must not normalize to an option flag: {item!r}"
        raise ValueError(msg)
    if Path(norm).suffix in {".py", ".pyi"}:
        return Path(norm).parent.as_posix()
    return norm


def normalize_roots(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        msg = "Expected a list or tuple of source roots."
        raise TypeError(msg)
    roots = {_normalize_one(item) for item in raw}
    if not roots:
        msg = "Expected at least one source root."
        raise ValueError(msg)
    return (".",) if "." in roots else tuple(sorted(roots))


def preview_roots(preview: str) -> object:
    if not preview:
        return None
    section = tomllib.loads(preview).get("python")
    return section.get("source_roots") if isinstance(section, dict) else None


def python_source_roots(project: Project, explicit: object = None) -> tuple[str, ...]:
    if explicit is not None:
        return normalize_roots(explicit)
    policy = project.policy.get("python", {})
    if "source_roots" in policy:
        return normalize_roots(policy["source_roots"])
    raw_excludes = policy.get("exclude_paths")
    excludes = (
        tuple(norm_rel(item) for item in raw_excludes if isinstance(item, str))
        if isinstance(raw_excludes, list)
        else DEFAULT_EXCLUDE_PATHS
    )
    detected = detect_source_roots(
        project.root, excludes, parsed_pyproject=project.manifests["python"]
    )
    if detected:
        return normalize_roots(detected)
    scripts = sorted(
        path
        for path in project.files
        if "/" not in path
        and path.endswith(".py")
        and path != "conftest.py"
        and not path.startswith("test_")
    )
    if scripts:
        return normalize_roots(scripts)
    return ("src",)


def has_bare_cov(command: list[str] | tuple[str, ...]) -> bool:
    return any(
        arg == "--cov" and (index + 1 == len(command) or command[index + 1].startswith("-"))
        for index, arg in enumerate(command)
    )


def omit_bare_cov(command: list[str] | tuple[str, ...]) -> list[str]:
    return [
        arg
        for index, arg in enumerate(command)
        if not (
            arg == "--cov" and (index + 1 == len(command) or command[index + 1].startswith("-"))
        )
    ]


def scope_pytest_command(command: list[str] | tuple[str, ...], roots: tuple[str, ...]) -> list[str]:
    normalized = normalize_roots(roots)
    scoped: list[str] = []
    for index, arg in enumerate(command):
        if arg == "--cov" and (index + 1 == len(command) or command[index + 1].startswith("-")):
            scoped.extend(f"--cov={root}" for root in normalized)
        else:
            scoped.append(arg)
    return scoped


def scope_python(
    project: Project,
    command: list[str],
    warnings: list[str] | None = None,
    roots: object = None,
) -> list[str]:
    mode = coverage_mode(project, warnings)
    if mode == "bare":
        return list(command)
    if mode == "omit":
        return omit_bare_cov(command)
    return scope_pytest_command(command, python_source_roots(project, explicit=roots))


def includes_tasks(original: str, proposed: str) -> bool:
    try:
        actual = tomllib.loads(original)
    except tomllib.TOMLDecodeError:
        return False
    for engine, suite in tomllib.loads(proposed).items():
        section = table(actual.get(engine, {}))
        if section.get("suite") != suite["suite"]:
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


def _generated_base(command: list[str] | tuple[str, ...]) -> list[str] | None:
    for head, tail in _GENERATED_SHAPES:
        if len(command) < len(head) + len(tail):
            continue
        tail_start = len(command) - len(tail)
        if tuple(command[: len(head)]) != head or tuple(command[tail_start:]) != tail:
            continue
        middle = command[len(head) : tail_start]
        if (
            not middle
            or list(middle) == ["--cov"]
            or all(arg.startswith("--cov=") and len(arg) > len("--cov=") for arg in middle)
        ):
            return [*head, "--cov", *tail]
    return None


def _generated_warning(
    command: list[str] | tuple[str, ...], desired: list[str], location: str
) -> str:
    flags = " ".join(arg for arg in desired if arg == "--cov" or arg.startswith("--cov="))
    if has_bare_cov(command):
        return _bare_cov_warning(location, flags) if flags else _omit_cov_warning(location)
    target = flags or "no --cov flag"
    return f"Preserved {location} with outdated coverage flags. Update it to match {target}."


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
    if (base := _generated_base(command)) is not None:
        desired = scope_python(project, base, warnings, roots)
        if list(command) == desired:
            return None, None
        return desired, _generated_warning(command, desired, location)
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
    if migrated == proposal.proposed or includes_tasks(migrated, proposal.proposed):
        return True, migrated if migrated != original else None
    return False, None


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
