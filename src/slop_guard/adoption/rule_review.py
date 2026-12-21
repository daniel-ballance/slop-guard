"""Connect project-specific rules to local evidence and highlight weak failure signals."""

import re
import tomllib

from slop_guard.adoption import fragments, fresh, scripts
from slop_guard.adoption.automation import REGRESSIONS, boundary_target
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.inventory import POLICY, Project, file_at, read, table
from slop_guard.discovery import norm_rel

RULES = ("composition", "custom-rules")
BOUNDARY = "local.boundaries"
FIELDS = {"source", "evidence", "reason"}
GENERIC = {
    "assert",
    "assertion",
    "assertionerror",
    "error",
    "exception",
    "fail",
    "failed",
    "failure",
    "expected",
    "received",
    "actual",
    "false",
    "true",
    "test",
    "tests",
    "pytest",
    "traceback",
    "valueerror",
    "runtimeerror",
    "typeerror",
    "exit",
    "code",
    "status",
    "mismatch",
    "invalid",
}


def reuse(settings: dict) -> bool:
    return settings.get("rationale", {}).get("composition", {}).get("reuse") == BOUNDARY


def validate(settings: dict, *, python_only: bool) -> None:
    entries = table(settings.get("rationale", {}))
    if entries.keys() - set(RULES):
        msg = "Use composition and custom-rules as rationale keys."
        raise ValueError(msg)
    for key, row in entries.items():
        fields = FIELDS
        if python_only and key == "composition" and isinstance(row, dict) and reuse(settings):
            fields = FIELDS | {"reuse"}
        if (
            not isinstance(row, dict)
            or row.keys() != fields
            or not all(isinstance(v, str) and v.strip() for v in row.values())
        ):
            msg = (
                f"Set rationale.{key} to a table with source, evidence and reason strings. "
                'For Python projects only, composition supports reuse = "local.boundaries".'
            )
            raise ValueError(msg)


def _problem(project: Project, entries: dict, key: str) -> str:
    if key not in entries:
        return "Missing rationale"
    row = entries[key]
    name = norm_rel(row["source"])
    if (
        name not in project.files
        or name.startswith("verification/")
        or name in (POLICY, "AGENTS.md")
    ):
        return f"Cite a project source, test or contract outside verification instead of {name}"
    if row["evidence"].strip() not in read(project.root, name):
        return f"Stale citation in {name}"
    reason = " ".join(row["reason"].casefold().split())
    if reason in {"todo", "tbd", "n/a", "required", row["evidence"].strip().casefold()}:
        return "Explain the specific failure this rule prevents"
    if any(
        " ".join(v["reason"].casefold().split()) == reason for k, v in entries.items() if k != key
    ):
        return "Identify the distinct risk for each rule"
    return ""


def pending(project: Project, *, missing_boundary: bool = False) -> dict[str, list[str]]:
    data = tomllib.loads(read(project.root, MANIFEST))
    missing: dict[str, list[str]] = {}
    for engine in project.engines:
        settings = table(data.get(engine, {}))
        validate(settings, python_only=project.engines == ("python",))
        if reuse(settings) and missing_boundary:
            missing["composition"] = [
                (
                    "Reuse needs the verified local.boundaries pair for one Python CLI package. "
                    "Restore its coverage or remove reuse and provide a separate composition check."
                )
            ]
        for key in RULES:
            if problem := _problem(project, table(settings.get("rationale", {})), key):
                missing.setdefault(key, []).append(f"[{engine}.rationale] {key} · {problem}")
    return missing


def _weak(value: str) -> bool:
    words = set(re.findall(r"\w+", value.casefold()))
    return all(w in GENERIC or w.isdecimal() for w in words)


MAX_SOURCE = 1_000_000


def _fragility(project: Project, name: str, row: dict) -> str:
    source = row.get("source")
    if isinstance(source, str) and source in project.files and row.get("capability") != "supply":
        try:
            if file_at(project.root, source).stat().st_size <= MAX_SOURCE:
                return fragments.advice(read(project.root, source), row, name)
        except (OSError, ValueError):
            return ""
    return ""


def warnings(project: Project, engine: str, settings: dict) -> list[str]:
    rows = [(MANIFEST, p) for p in settings.get("probe", [])]
    if engine == "python" and REGRESSIONS in project.files:
        rows.extend(
            (REGRESSIONS, c) for c in tomllib.loads(read(project.root, REGRESSIONS)).get("case", [])
        )
    notes = fresh.advice(settings, engine)
    hinted = set()
    if fresh.KEY not in settings:
        checks = scripts.checks_for(project, engine)
        notes.extend(scripts.advice(scripts.findings(project, engine, checks)))
    imports = [r for r in settings.get("imports", []) if r["capability"] == "composition"]
    if imports and (target := boundary_target(project)) is not None:
        folder = "src/" + target.split(".")[0] + "/"
        entrypoints = {folder + "cli.py", folder + "__main__.py"}
        if all(
            r["source"].startswith(folder)
            and r["source"] not in entrypoints
            and r["forbid"] == [target]
            for r in imports
        ):
            notes.append(
                f"Composition overlaps local.boundaries for {target}. Confirm both boundary "
                "checks passed before migrating. Preserve additional restrictions. See ADOPTION.md."
            )
    for index, (name, row) in enumerate(rows):
        if isinstance(row, dict) and (hint := _fragility(project, name, row)):
            notes.append(hint)
            hinted.add(index)
        if isinstance(row, dict) and isinstance(value := row.get("failure"), str) and _weak(value):
            key = row.get("capability", row.get("test"))
            notes.append(
                f"Generic failure {value!r} for {key} in {name}. An unrelated failure can match. "
                "Use a distinct assertion message naming the expected behavior."
            )
    if fresh.KEY not in settings:
        named = scripts.named(project, engine, settings.get("probe", []))
        notes.extend(scripts.probe_advice([row for row in named if row.index not in hinted]))
    return notes
