"""Bind narrowly scoped checks and recognize only the exact portable implementation."""

import hashlib
import json
import re
import tomllib

from slop_guard.adoption.engines import Reports
from slop_guard.adoption.interfaces import _reported
from slop_guard.adoption.inventory import Project, python_scripts, read, sources, table
from slop_guard.adoption.runtime import launcher
from slop_guard.adoption.setup import TASK_RUNNER, TASKS, generated_adapter
from slop_guard.adoption.stacks import DEFAULTS

LOCAL = "verification/check-local"
PREVIOUS_LOCAL = "e79c9e58fb9cf1153b5f6185612f310140d99d6acc8374b3488d0f5b14e331f4"
REGRESSIONS = "verification/regressions.toml"
DETAILS = {
    "evidence": "Stale and incomplete receipts rejected. Confirm hosted isolation.",
    "supply": "Frozen lock, stale-lock probe and block-style action pins. Review release policy.",
    "boundaries": "Library to CLI imports blocked. Review other layers and runtime imports.",
    "feedback": "Pytest assertions reject synthetic defects. Confirm actual incident history.",
}


def template() -> str:
    return launcher("local")


def generated_local(project: Project) -> bool:
    original = read(project.root, LOCAL)
    return original == template() or hashlib.sha256(original.encode()).hexdigest() in {
        PREVIOUS_LOCAL,
        "04ff50bedfed73d982d01747a6d14d3f42e2a1f5be1de788035d4a9ce41a63dc",
    }


def _entries(project: Project, *, exhaustive: bool = False) -> list[str]:
    py = tomllib.loads(read(project.root, "pyproject.toml"))
    scripts = python_scripts(py, project.manager("python"))
    modules = set()
    for value in scripts.values():
        module = str(value).partition(":")[0].strip()
        package = module.split(".")[0]
        if (
            re.fullmatch(r"[a-zA-Z_]\w*\.cli", module)
            and {f"src/{package}/cli.py", f"src/{package}/__init__.py"} <= project.files
        ):
            modules.add(module)
        elif exhaustive:
            return []
    return sorted(modules)


def boundary_target(project: Project) -> str | None:
    manager = project.manager("python")
    if project.engines != ("python",) or not manager or manager.lock not in project.files:
        return None
    entries = _entries(project, exhaustive=True)
    if len(entries) != 1 or read(project.root, LOCAL) != template():
        return None
    folder = "src/" + entries[0].split(".")[0] + "/"
    files = sources(project, "python")
    if folder + "cli.py" not in files or any(not p.startswith(folder) for p in files):
        return None
    return entries[0]


def commands(project: Project, engine: str) -> dict[str, list[str]]:
    available: dict[str, list[str]] = {}
    manager = project.manager(engine)
    if not manager or manager.lock not in project.files:
        return {}
    binding = [] if manager == DEFAULTS[engine] else [manager.name]
    if engine == "python":
        available["supply"] = binding
        if entries := _entries(project):
            available["boundaries"] = entries
        if REGRESSIONS in project.files:
            available["feedback"] = binding
    elif "pnpm-workspace.yaml" not in project.files and not project.manifests[engine].get(
        "workspaces"
    ):
        available["supply"] = binding
    result = {}
    for key, entries in available.items():
        spec = json.dumps([engine, key, *entries])
        prefix = ["uv", "run", "--no-project", "--python", "3.12", "python", "-I", LOCAL, spec]
        result[f"local.{key}"] = [*prefix, "positive"]
        result[f"local.{key}.negative"] = [*prefix, "negative"]
    return result


def _verified(project: Project, engine: str, report: dict[str, object]) -> set[str]:
    if report.get("ok") is not True:
        return set()
    result = set()
    roots = project.policy.get(engine, {}).get("source_roots", [])
    paths = {p for area in project.verification[engine].areas for p in area.paths}
    if (
        report.get("receipt_probes") == ["stale", "missing-junit"]
        and isinstance(roots, list)
        and roots
        and all(r in paths or "." in paths for r in roots)
    ):
        result.add("evidence")
    if (
        not generated_local(project)
        or project.verification[engine].runner != tuple(TASK_RUNNER)
        or not generated_adapter(project.root)
    ):
        return result
    tasks = tomllib.loads(read(project.root, TASKS))
    configured = table(table(tasks.get(engine, {})).get("checks", {}))
    required = {
        name
        for area in project.verification[engine].areas
        if "." in area.paths
        for name in area.checks
    }
    passed = {
        name
        for name, command in commands(project, engine).items()
        if name in required and configured.get(name) == command and _reported(report, name)
    }
    return result | {key for key in DETAILS if {f"local.{key}", f"local.{key}.negative"} <= passed}


def controls(project: Project, reports: Reports) -> dict[str, str]:
    if not reports or not project.engines:
        return {}
    checked = [_verified(project, eng, reports.get(eng, {})) for eng in project.engines]
    common = set.intersection(*checked)
    return {key: text for key, text in DETAILS.items() if key in common}
