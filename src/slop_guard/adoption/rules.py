"""Declarative checks. Keep project-owned commands separate from scanner-owned challenges."""

import tomllib

from slop_guard.adoption import (
    deadlines,
    fragments,
    fresh,
    guidance,
    rule_review,
    startup,
    terminal,
    toolchains,
    trials,
)
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.engines import Reports
from slop_guard.adoption.interfaces import _reported
from slop_guard.adoption.inventory import Project, read, table
from slop_guard.adoption.setup import TASK_RUNNER, TASKS, generated_adapter
from slop_guard.adoption.timing import ONCE
from slop_guard.discovery import norm_rel

BRIDGE = "verification/check-rules"
LAUNCH = '''"""Delegate to the same isolated Slop Guard installation that started verification."""
import os
import sys

if python := os.getenv("SLOP_GUARD_SCANNER_PYTHON"):
    entry = "from slop_guard.adoption.rule_runner import main; sys.exit(main())"
    os.execv(python, [python, "-I", "-c", "import sys; " + entry, *sys.argv[1:]])
guard = os.getenv("SLOP_GUARD_LAUNCHER", "guard")
os.execvp(guard, [guard, "rules", *sys.argv[1:]])
'''
STANDARD = {"history", "duplication", "types"}
EXTENSIONS = {
    "feedback",
    "supply",
    "format",
    "composition",
    "examples",
    "properties",
    "custom-rules",
    "instructions",
    "performance",
    "library",
    "terminal",
    "live",
    "boundaries",
    "safe-io",
    "api",
    "database",
    "worker",
}
MIN_LINES = 4
MAX_LINES = 50
DEFAULTS = 'history = "conventional"\nduplicate_lines = 8\n'
DETAILS = {
    "exceptions": "Expired waiver rejected. Review live shims and retirement triggers.",
    "shape": "Oversized function and inline suppression rejected.",
    "history": "Commit subjects checked. Confirm the merge strategy and hooks.",
    "duplication": "Copied blocks rejected. Review generated files and unused code separately.",
    "supply": "Manifest edit rejected. Review lock scope, action pins and upgrade policy.",
    "format": "Formatter rejected a defect in a sampled file. Review remaining scopes.",
    "types": "Type errors rejected in sampled source and test files. Review other build targets.",
    "live": "Installed CLI journeys checked. Confirm the full journey inventory.",
    "library": "Installed Python API results checked. Confirm compatibility across runtimes.",
    fresh.KEY: fresh.DETAIL,
}


def template(engines: tuple[str, ...]) -> str:
    return "\n".join(f"[{engine}]\n{DEFAULTS}" for engine in engines)


def _clock(probe: dict, settings: dict) -> None:
    slow, defect = probe.get("slow_ms"), probe.get("defect_ms")
    message = probe.get("failure")
    if (
        set(probe) - {"argv", "budget_ms"} != {"capability", "slow_ms", "defect_ms", "failure"}
        or probe["capability"] != "performance"
        or type(slow) is not int
        or type(defect) is not int
        or not 0 < slow < defect
        or not isinstance(message, str)
        or not message.strip()
        or "performance" not in table(settings.get("checks", {}))
    ):
        msg = (
            "Declare checks.performance and a performance probe with failure and positive "
            "integer slow_ms < defect_ms. Keep source edits in separate probes."
        )
        raise ValueError(msg)


def managed(settings: dict) -> set[str]:
    names = {p["capability"] for p in settings.get("imports", [])}
    if "instructions" in settings:
        names.add("instructions")
    if startup.cases(settings):
        names.add("performance")
    return names


def _probes(settings: dict) -> set[str]:
    probes = settings.get("probe", [])
    if not isinstance(probes, list):
        msg = f"Use an array of probe tables in {MANIFEST}."
        raise TypeError(msg)
    keys = (
        {"terminal"} if any("probe_delay_ms" in t for t in settings.get("terminal", [])) else set()
    )
    keys.update(managed(settings))
    for entry in probes:
        probe = table(entry)
        if "slow_ms" in probe or "defect_ms" in probe:
            _clock(probe, settings)
            deadlines.validate(probe, settings.get("terminal", []))
            keys.add("performance")
            continue
        if (
            set(probe) - {"slow"} != {"capability", "source", "current", "defect", "failure"}
            or not all(isinstance(v, str) and v.strip() for v in probe.values())
            or probe["current"] == probe["defect"]
            or probe["capability"] not in EXTENSIONS
            or (
                "slow" in probe
                and (
                    probe["capability"] not in ("terminal", "performance")
                    or probe["slow"] in (probe["current"], probe["defect"])
                )
            )
        ):
            msg = (
                f"Expected capability, source, current, defect and failure in {MANIFEST}. "
                "Only terminal and performance probes accept a distinct slow control."
            )
            raise ValueError(msg)
        for field in ("slow", "defect"):
            count = str(probe.get(field, "")).count(ONCE)
            if count and (count > 1 or probe["capability"] not in ("terminal", "performance")):
                msg = "Use {{once}} at most once per terminal or performance edit."
                raise ValueError(msg)
        fragments.validate(probe)
        norm_rel(str(probe["source"]))
        keys.add(str(probe["capability"]))
    return keys


def _builtins(settings: dict, checks: dict) -> None:
    guidance.validate(settings)
    startup.validate(settings)
    for case in startup.cases(settings):
        deadlines.headroom(case["argv"], case["budget_ms"], settings.get("terminal", []))
    if managed(settings) & checks.keys():
        msg = "Choose either a built-in declaration or a checks command for each capability."
        raise ValueError(msg)


def _lock_probes(engine: str, settings: dict) -> None:
    manifest = "pyproject.toml" if engine == "python" else "package.json"
    for probe in settings.get("probe", []):
        if probe["capability"] == "supply" and probe["source"] != manifest:
            msg = f"Change a dependency in {manifest} and require a stale-lock diagnostic."
            raise ValueError(msg)


def settings_for(project: Project, engine: str) -> dict:
    source = (
        read(project.root, MANIFEST) if MANIFEST in project.files else template(project.engines)
    )
    data = tomllib.loads(source)
    settings = table(data.get(engine, {}))
    keys = {
        "history",
        "duplicate_lines",
        "checks",
        "probe",
        "terminal",
        "instructions",
        "startup",
        "rationale",
        fresh.KEY,
    }
    if engine == "python":
        keys.update({"cli", "api", "imports"})
    if data.keys() - set(project.engines) or settings.keys() - keys:
        msg = f"Unknown engine or field in {MANIFEST}."
        raise ValueError(msg)
    lines = settings.get("duplicate_lines", 8)
    if type(lines) is not int or not MIN_LINES <= lines <= MAX_LINES:
        msg = f"Choose duplicate_lines between {MIN_LINES} and {MAX_LINES}."
        raise ValueError(msg)
    if settings.get("history", "conventional") not in ("conventional", "conventional-title"):
        msg = "Choose conventional or conventional-title history."
        raise ValueError(msg)
    checks = table(settings.get("checks", {}))
    rule_review.validate(settings, python_only=project.engines == ("python",))
    if "terminal" in settings:
        terminal.validate(settings["terminal"])
    fresh.validate(settings, engine)
    _builtins(settings, checks)
    probes = _probes(settings)
    _lock_probes(engine, settings)
    if rule_review.reuse(settings) and "composition" in probes | checks.keys():
        msg = (
            "Use local.boundaries or a separate composition rule. Preserve any extra restrictions."
        )
        raise ValueError(msg)
    if "terminal" in settings and ("terminal" in checks or "terminal" not in probes):
        msg = (
            "Add probe_delay_ms to one terminal case or use a terminal probe. Omit checks.terminal."
        )
        raise ValueError(msg)
    for key, args in checks.items():
        if (
            key not in STANDARD | probes
            or not isinstance(args, list)
            or not args
            or not all(isinstance(arg, str) and arg for arg in args)
        ):
            msg = f"Provide an argument array and a supported challenge for {key} in {MANIFEST}."
            raise ValueError(msg)
    return settings


def command(engine: str, key: str) -> list[str]:
    return ["uv", "run", "--no-project", "--python", "3.12", "python", "-I", BRIDGE, engine, key]


def _challenges(engine: str, settings: dict, formatting: object) -> set[str]:
    probes = _probes(settings)
    if toolchains.diagnostics(engine, formatting):
        probes.add("format")
    return probes


def required_challenges(project: Project) -> set[str]:
    required = STANDARD.copy()
    if MANIFEST in project.files:
        required.add(fresh.KEY)
        tasks = tomllib.loads(read(project.root, TASKS))
        for engine in project.engines:
            settings = settings_for(project, engine)
            checks = table(table(tasks.get(engine, {})).get("checks", {}))
            required.update(_challenges(engine, settings, checks.get("adoption.format")))
            if rule_review.reuse(settings):
                required.add("composition")
    return required


def bind(project: Project, engine: str, commands: dict[str, list[str]], existing: dict) -> None:
    settings = settings_for(project, engine)
    for key in ("history", "duplication"):
        commands.setdefault("adoption." + key, command(engine, key))
    declared = [*settings.get("checks", {}), *sorted(managed(settings))]
    owned = managed(settings) | (settings.keys() & {"terminal", fresh.KEY})
    declared.extend(sorted(settings.keys() & {"terminal", fresh.KEY}))
    for key in declared:
        name = "adoption." + key
        expected = command(engine, key)
        if (name in existing and existing[name] != expected) or (key in owned and name in commands):
            msg = f"Existing {name} in {TASKS}. Reconcile it before declaring it in {MANIFEST}."
            raise ValueError(msg)
        commands[name] = expected
    _bind_challenges(engine, settings, commands, existing)


def _bind_challenges(
    engine: str, settings: dict, commands: dict[str, list[str]], existing: dict
) -> None:
    formatting = existing.get("adoption.format", commands.get("adoption.format"))
    probes = _challenges(engine, settings, formatting)
    for key in sorted(STANDARD | probes):
        check = "adoption." + key
        if check in commands or check in existing:
            commands["challenge." + key] = command(engine, "challenge." + key)
        elif key in probes:
            msg = f"No {check} command to challenge. Define it in {MANIFEST}."
            raise ValueError(msg)
    for name, key in (("cli", "live"), ("api", "library")):
        if name in settings:
            commands["contract." + key] = command(engine, "contract." + key)


def bind_trials(project: Project, engine: str, commands: dict, existing: dict) -> None:
    name = "challenge." + trials.KEY
    if trials.applicable(project, engine, {**existing, **commands}):
        commands[name] = command(engine, name)


def untried(project: Project, reports: Reports) -> set[str]:
    name, missing = "challenge." + trials.KEY, set()
    for engine in project.engines if TASKS in project.files else ():
        checks = trials.checks_for(project, engine)
        areas = project.verification[engine].areas
        required = any(name in a.checks for a in areas if "." in a.paths)
        ran = checks.get(name) == command(engine, name) and _reported(reports.get(engine, {}), name)
        if not (required and ran):
            missing.update(pair.key for pair in trials.pairs(project, checks))
    return missing


def _confirmed(project: Project, engine: str, report: dict[str, object]) -> set[str]:
    if (
        project.verification[engine].runner != tuple(TASK_RUNNER)
        or not generated_adapter(project.root)
        or read(project.root, BRIDGE) != LAUNCH
        or MANIFEST not in project.files
    ):
        return set()
    settings = settings_for(project, engine)
    tasks = tomllib.loads(read(project.root, TASKS))
    checks = table(table(tasks.get(engine, {})).get("checks", {}))
    required = {k for a in project.verification[engine].areas if "." in a.paths for k in a.checks}
    passed = {k for k in required if k in checks and _reported(report, k)}
    result = set()
    if (
        engine == "python"
        and "challenge.static" in passed
        and checks["challenge.static"] == command(engine, "challenge.static")
    ):
        result.update({"shape", "exceptions"})
    for key in STANDARD | _challenges(engine, settings, checks.get("adoption.format")):
        name = "challenge." + key
        if (
            name in passed
            and "adoption." + key in passed
            and checks[name] == command(engine, name)
            and (key not in managed(settings) or checks["adoption." + key] == command(engine, key))
        ):
            result.add(key)
    for section, key in (("cli", "live"), ("api", "library"), (fresh.KEY, fresh.KEY)):
        name = ("adoption." if section == key else "contract.") + key
        expected = command(engine, key if section == key else name)
        if section in settings and name in passed and checks[name] == expected:
            result.add(key)
    return result


def challenged(project: Project, reports: Reports) -> dict[str, str]:
    if not project.engines or not reports:
        return {}
    sets = [_confirmed(project, eng, reports.get(eng, {})) for eng in project.engines]
    return {k: DETAILS.get(k, "Specific project defect rejected.") for k in set.intersection(*sets)}
