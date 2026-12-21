"""Guide a project that ships an importable library and no command."""

import json

from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.interfaces import Distribution, distributions
from slop_guard.adoption.inventory import Project

LIVE = "Installed library journeys checked. Confirm the full journey inventory."
INSTALLS = {
    "python": "builds the wheel and installs it into a clean environment",
    "ts": "packs the package and installs the tarball into an empty package",
}


def shipped(project: Project) -> dict[str, Distribution]:
    specs = distributions(project)
    if specs and all(spec.imports and not spec.commands for spec in specs.values()):
        return specs
    return {}


def _startup(spec: Distribution) -> str:
    name = spec.imports[0]
    if spec.engine == "ts":
        return (
            "Use an argv that builds the package when needed, imports its built entry in a "
            "new Node process and prints one documented result. A short script under "
            "verification/ can run both steps."
        )
    prefix = spec.manager.prefix if spec.manager else ()
    argv = [*prefix, "python", "-c", f"import {name}; print({name}.FUNCTION(ARGUMENTS))"]
    first = "" if spec.manager else " Put this project's own run command first."
    return (
        f"Import {name} in a new interpreter and print one documented result, for example "
        f"argv = {json.dumps(argv)}.{first}"
    )


def _one(spec: Distribution, key: str) -> str:
    engine, name = spec.engine, spec.imports[0]
    if key == "performance":
        return (
            f"In {MANIFEST} add [{engine}.startup] with argv, output and budget_ms. "
            f"{_startup(spec)} No probe or command-line program is needed."
        )
    return (
        f"In {MANIFEST} set {key} under [{engine}.checks] to a command that "
        f"{INSTALLS[engine]} outside the source tree, imports {name} by that name and "
        "asserts documented results, including one call with optional arguments omitted. "
        "Print a distinct message for each failed assertion. Add a probe with "
        f'capability = "{key}", source, current, defect and that message as failure. '
        "Keep local variable names out of current and defect."
    )


def recipe(project: Project, key: str) -> str:
    specs = shipped(project)
    keys = {"live", "performance"} | ({"library"} if "python" not in specs else set())
    if not specs or key not in keys:
        return ""
    opening = "This project ships a library and no command, so command-line cases do not apply. "
    steps = " ".join(_one(spec, key) for spec in specs.values())
    return f"{opening}{steps} No script pair is needed. See ADOPTION.md."
