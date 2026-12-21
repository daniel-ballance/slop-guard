"""Shared rendering, matching, and safe merging for verification/guard-tasks.toml."""

import re
import tomllib

from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.interfaces import Distribution, distributions
from slop_guard.adoption.inventory import POLICY, Project, table
from slop_guard.adoption.suite_match import compatible_suite
from slop_guard.adoption.toml_text import (
    append_section,
    deep_equal,
    format_value,
    replace_section_assignment,
    require_equal,
    scan_sections,
)

type Commands = dict[str, list[str]]

_ALWAYS_RUN_RE = re.compile(
    r"""^[ \t]*(?:always_run_suite|"always_run_suite"|'always_run_suite')[ \t]*="""
)


def render_tasks(runners: dict[str, list[str]], specs: dict[str, Distribution]) -> str:
    sections = []
    for engine, suite in runners.items():
        task = specs[engine].task() if engine in specs else ""
        sections.append(
            f"[{engine}]\nsuite = {format_value(suite)}\n\n[{engine}.checks]\n"
            f"{task}\n[{engine}.reports]\n"
        )
    return "\n".join(sections)


def bind_checks(tasks: str, engine: str, commands: Commands, *, allow_create: bool = False) -> str:
    header = f"[{engine}.checks]\n"
    content = "".join(
        f"{format_value(key)} = {format_value(command)}\n"
        for key, command in sorted(commands.items())
    )
    count = tasks.count(header)
    if count == 1:
        updated = tasks.replace(header, header + content, 1)
    elif count == 0 and allow_create:
        parsed = tomllib.loads(tasks)
        if (
            engine not in parsed
            or not isinstance(parsed[engine], dict)
            or "checks" in parsed[engine]
        ):
            msg = f"Expected one {header.strip()} section in {TASKS}. Merge named tasks manually."
            raise ValueError(msg)
        sep = "\n" if tasks.endswith("\n") else "\n\n"
        updated = f"{tasks}{sep}{header}{content}"
    else:
        msg = f"Expected one {header.strip()} section in {TASKS}. Merge named tasks manually."
        raise ValueError(msg)
    expected = tomllib.loads(tasks)
    expected[engine].setdefault("checks", {}).update(commands)
    if not deep_equal(tomllib.loads(updated), expected):
        msg = f"Cannot safely extend custom {TASKS}."
        raise ValueError(msg)
    return updated


def _plan_engine_merge(
    project: Project,
    engine: str,
    actual: dict[str, object],
    want_section: dict[str, object],
) -> tuple[bool, Commands]:
    act_section = table(actual.get(engine, {}))
    act_reports = table(act_section.get("reports", {}))
    act_suite = act_section.get("suite")
    want_suite = want_section["suite"]
    if act_suite != want_suite:
        scripts = table(project.manifests[engine].get("scripts", {}))
        if not compatible_suite(engine, act_suite, project.manager(engine), act_reports, scripts):
            return False, {}
    act_checks = table(act_section.get("checks", {}))
    want_checks = table(want_section.get("checks", {}))
    if any(key in act_checks and act_checks[key] != cmd for key, cmd in want_checks.items()):
        return False, {}
    prefix = f"installed.{engine}."
    want_installed = {key for key in want_checks if key.startswith(prefix)}
    act_installed = {key for key in act_checks if key.startswith(prefix)}
    if want_installed and act_installed and not (want_installed <= act_installed):
        return False, {}
    missing = {
        key: cmd
        for key, cmd in want_checks.items()
        if key not in act_checks and isinstance(cmd, list)
    }
    if missing and (set(act_reports) - {"coverage.info"}):
        return False, {}
    return True, missing


def legacy_migration_hint(
    project: Project, specs: dict[str, Distribution], *, tasks: bool, upgrade: bool
) -> str:
    """Return an actionable migration hint when legacy pyproject.toml policy blocks setup."""
    if "python" not in project.engines or project.python_policy == POLICY:
        return ""
    if tasks or upgrade or ("python" in distributions(project) and "python" not in specs):
        return (
            "Legacy Python policy is in pyproject.toml. Run `guard migrate --plan` "
            "(or `guard migrate --tasks --plan`) to relocate it to slop-guard.toml."
        )
    return ""


def merge_tasks(project: Project, original: str, proposed: str) -> tuple[bool, str]:
    """Accept compatible custom guard-tasks.toml and safely insert missing installed checks."""
    try:
        actual = tomllib.loads(original)
        wanted = tomllib.loads(proposed)
    except (tomllib.TOMLDecodeError, TypeError, ValueError):
        return False, original
    missing_by_engine: dict[str, Commands] = {}
    for engine, raw_section in wanted.items():
        try:
            ok, missing = _plan_engine_merge(project, engine, actual, table(raw_section))
        except (TypeError, ValueError):
            return False, original
        if not ok:
            return False, original
        if missing:
            missing_by_engine[engine] = missing
    if not missing_by_engine:
        return True, original
    merged = original
    try:
        for engine, commands in missing_by_engine.items():
            merged = bind_checks(merged, engine, commands, allow_create=True)
    except (tomllib.TOMLDecodeError, TypeError, ValueError):
        return False, original
    return True, merged


def _render_python_tasks_block(suite: list[str], *, always_run_suite: bool) -> str:
    extra = "always_run_suite = true\n" if always_run_suite else ""
    return (
        f"[python]\nsuite = {format_value(suite)}\n{extra}\n[python.checks]\n\n[python.reports]\n"
    )


def _expected_new_python(suite: list[str], *, always_run_suite: bool) -> dict[str, object]:
    section: dict[str, object] = {"suite": suite, "checks": {}, "reports": {}}
    if always_run_suite:
        section["always_run_suite"] = True
    return section


def _insert_python_additions(raw: str, additions: list[str]) -> str | None:
    out: list[str] = []
    inserted = False
    for header, lines in scan_sections(raw):
        if header == ("python",) and not inserted:
            head = lines[0] if lines[0].endswith("\n") else lines[0] + "\n"
            out.extend([head, *additions, *lines[1:]])
            inserted = True
        else:
            out.extend(lines)
    return "".join(out) if inserted else None


def _update_existing_python(
    original: dict[str, object], existing_raw: str, suite: list[str], *, always_run_suite: bool
) -> str:
    py_section = dict(table(original["python"]))
    updated = existing_raw
    additions: list[str] = []
    if "suite" not in py_section:
        additions.append(f"suite = {format_value(suite)}\n")
        py_section["suite"] = suite
    if always_run_suite and py_section.get("always_run_suite") is not True:
        if "always_run_suite" in py_section:
            replaced = replace_section_assignment(
                updated, ("python",), _ALWAYS_RUN_RE, "always_run_suite = true"
            )
            if replaced is None:
                msg = f"Cannot safely update [python] in {TASKS}."
                raise ValueError(msg)
            updated = replaced
        else:
            additions.append("always_run_suite = true\n")
        py_section["always_run_suite"] = True
    if not additions and updated == existing_raw:
        return existing_raw
    if additions:
        inserted = _insert_python_additions(updated, additions)
        if inserted is None:
            msg = f"Cannot safely update [python] in {TASKS}."
            raise ValueError(msg)
        updated = inserted
    require_equal(tomllib.loads(updated), {**original, "python": py_section}, f"updating {TASKS}")
    return updated


def merge_python_tasks_section(
    existing_raw: str, suite: list[str], *, always_run_suite: bool
) -> str:
    """Create or update [python] suite settings in verification/guard-tasks.toml."""
    if not existing_raw:
        rendered = _render_python_tasks_block(suite, always_run_suite=always_run_suite)
        expected = {"python": _expected_new_python(suite, always_run_suite=always_run_suite)}
        require_equal(tomllib.loads(rendered), expected, f"rendering {TASKS}")
        return rendered
    original = tomllib.loads(existing_raw)
    if "python" not in original:
        updated = append_section(
            existing_raw,
            _render_python_tasks_block(suite, always_run_suite=always_run_suite),
        )
        expected = {
            **original,
            "python": _expected_new_python(suite, always_run_suite=always_run_suite),
        }
        require_equal(tomllib.loads(updated), expected, f"updating {TASKS}")
        return updated
    return _update_existing_python(original, existing_raw, suite, always_run_suite=always_run_suite)
