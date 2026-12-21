"""Validation and planning helpers for task-runner conversion during migration."""

import tomllib
from typing import TypeGuard

from slop_guard.adoption import adapter
from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.inventory import Project, table
from slop_guard.adoption.policy_text import read_raw
from slop_guard.adoption.runtime import launcher
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, _runner, generated_adapter
from slop_guard.adoption.suite_match import compatible_suite
from slop_guard.adoption.taskfiles import merge_python_tasks_section
from slop_guard.requirements import Verification, parse_verification


def valid_argv(command: object) -> TypeGuard[list[str]]:
    """Return True when command is a nonempty string argv list with non-blank executable."""
    return (
        isinstance(command, list)
        and bool(command)
        and all(adapter.valid_argument(arg) for arg in command)
        and bool(command[0].strip())
    )


def _required_checks(verif: Verification) -> set[str]:
    overridden = {
        name for name, runner in verif.profiles if runner and runner != tuple(TASK_RUNNER)
    }
    needed = {check for area in verif.areas for check in area.checks}
    for area in verif.areas:
        for prof, checks in area.profile_checks:
            if prof not in overridden:
                needed.update(checks)
    return needed


def _required_reports(verif: Verification) -> set[str]:
    needed: set[str] = set()
    if any(area.regressions for area in verif.areas):
        needed.add("regressions.json")
    if any("mutation" in area.gates for area in verif.areas):
        needed.add("mutation.txt")
    if any("conformance" in area.gates for area in verif.areas):
        needed.add("conformance.json")
    return needed


def check_required_bindings(
    verif: Verification, existing_checks: dict[str, object], existing_reports: dict[str, object]
) -> None:
    """Verify every required check and report binding is a valid nonempty string argv list."""
    needed_checks = _required_checks(verif)
    if missing := sorted(
        name for name in needed_checks if not valid_argv(existing_checks.get(name))
    ):
        msg = f"Missing or invalid required check binding(s) in {TASKS}: {', '.join(missing)}."
        raise ValueError(msg)
    needed_reports = _required_reports(verif)
    if missing_rep := sorted(
        name for name in needed_reports if not valid_argv(existing_reports.get(name))
    ):
        msg = f"Missing or invalid required report binding(s) in {TASKS}: {', '.join(missing_rep)}."
        raise ValueError(msg)


def _resolve_existing_task_suite(
    project: Project, existing_py: dict[str, object]
) -> tuple[list[str], bool]:
    if "suite" in existing_py:
        existing_suite = existing_py["suite"]
        if not valid_argv(existing_suite):
            msg = f"Invalid [python] suite in {TASKS}; expected a nonempty string argv list."
            raise ValueError(msg)
        return list(existing_suite), bool(existing_py.get("always_run_suite", False))
    generated = _runner(project, "python", starter=False)
    if not generated:
        msg = f"Cannot generate a locked Python measured suite for {TASKS}."
        raise ValueError(msg)
    return generated, False


def _resolve_target_suite(
    project: Project,
    verif: Verification,
    existing_py: dict[str, object],
    existing_reports: dict[str, object],
) -> tuple[list[str], bool]:
    manager = project.manager("python")
    locked_manager = manager if manager is not None and manager.lock in project.files else None
    old_runner = list(verif.runner)
    if old_runner == TASK_RUNNER:
        return _resolve_existing_task_suite(project, existing_py)
    if old_runner:
        if locked_manager is None:
            msg = f"Cannot convert Python runner to {ADAPTER} without a lockfile."
            raise ValueError(msg)
        if not compatible_suite("python", old_runner, locked_manager, existing_reports, {}):
            msg = f"Cannot convert non-standard or opaque Python runner to {ADAPTER} automatically."
            raise ValueError(msg)
        if "suite" in existing_py and existing_py["suite"] != old_runner:
            msg = f"Conflicting [python] suite in {TASKS}; reconcile manually."
            raise ValueError(msg)
        return old_runner, True
    if "suite" in existing_py:
        existing_suite = existing_py["suite"]
        if not valid_argv(existing_suite) or not compatible_suite(
            "python", existing_suite, locked_manager, existing_reports, {}
        ):
            msg = f"Incompatible [python] suite in {TASKS}."
            raise ValueError(msg)
        return list(existing_suite), False
    generated = _runner(project, "python", starter=False)
    if not generated:
        msg = (
            "Cannot generate a locked Python measured suite; "
            "add pytest, pytest-cov, and a lockfile."
        )
        raise ValueError(msg)
    return generated, False


def plan_tasks(
    project: Project, verif_dict: dict[str, object] | None
) -> tuple[dict[str, object], dict[str, str]]:
    """Validate task bindings and plan run-guard and guard-tasks.toml edits."""
    verif = parse_verification(verif_dict or {})
    adapter_raw = read_raw(project.root, ADAPTER)
    if adapter_raw and not generated_adapter(project.root):
        msg = f"Refusing to overwrite custom {ADAPTER}."
        raise ValueError(msg)
    tasks_raw = read_raw(project.root, TASKS)
    existing_tasks = tomllib.loads(tasks_raw) if tasks_raw else {}
    existing_py = table(existing_tasks.get("python", {}))
    if existing_py:
        adapter.prepare_commands(existing_py, "python")
    existing_checks = table(existing_py.get("checks", {}))
    existing_reports = table(existing_py.get("reports", {}))
    check_required_bindings(verif, existing_checks, existing_reports)
    suite, always_run = _resolve_target_suite(project, verif, existing_py, existing_reports)
    updated_verif = dict(verif_dict or {})
    updated_verif["runner"] = list(TASK_RUNNER)
    updated_tasks = merge_python_tasks_section(tasks_raw, suite, always_run_suite=always_run)
    edits: dict[str, str] = {}
    adapter_text = launcher("runner")
    if adapter_raw != adapter_text:
        edits[ADAPTER] = adapter_text
    if tasks_raw != updated_tasks:
        edits[TASKS] = updated_tasks
    return updated_verif, edits
