"""Connect existing tools and project-authored pairs without replacing custom commands."""

import json
import tomllib

from slop_guard.adoption import adapter, automation, rules, toolchains, trials
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.interfaces import distributions
from slop_guard.adoption.inventory import POLICY, Project, exclude_paths, read, table
from slop_guard.adoption.progress import EXTERNAL
from slop_guard.adoption.runtime import launcher
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Changes, generated_adapter
from slop_guard.defaults import DEFAULT_EXCLUDE_PATHS
from slop_guard.discovery import is_path_excluded
from slop_guard.requirements import parse_verification

SUFFIXES = {"python": (".py",), "ts": (".ts", ".tsx", ".mts", ".cts")}

type Commands = dict[str, list[str]]


def pair(engine: str, key: str) -> tuple[str, str]:
    suffix = "py" if engine == "python" else "ts"
    prefix = f"verification/adoption/{key}"
    return f"{prefix}.{suffix}", f"{prefix}.negative.{suffix}"


def _tools(
    project: Project, engine: str, existing: dict | None = None, warnings: list[str] | None = None
) -> Commands:
    commands = toolchains.commands(
        project, engine, existing or {}, warnings if warnings is not None else []
    )
    if engine == "python" and (manager := project.manager(engine)):
        if manager.lock in project.files:
            commands["lock." + manager.name] = list(manager.check)
        if "tach" in project.available[engine] and "tach.toml" in project.files:
            commands["adoption.boundaries"] = [*manager.prefix, "tach", "check"]
            commands["boundaries.external"] = [*manager.prefix, "tach", "check-external"]
    return commands


def _pairs(project: Project, engine: str, warnings: list[str]) -> Commands:
    commands: Commands = {}
    manager = project.manager(engine)
    if engine == "python" and not manager:
        return {}
    prefix = [*manager.prefix, "python", "-I"] if manager and engine == "python" else ["node"]
    for row in assess(project, {}):
        key = str(row["id"])
        if not row["selected"] or key in EXTERNAL or key in ("inventory", "ci"):
            continue
        good, bad = pair(engine, key)
        files = {good, bad} & project.files
        if not files:
            continue
        if not all(read(project.root, path).strip() for path in (good, bad)):
            warnings.append(f"Provide both {good} and {bad} before binding {key}.")
            continue
        commands[f"adoption.{key}"] = [*prefix, good]
        commands[f"adoption.{key}.negative"] = [*prefix, bad]
    return commands


def _bind(tasks: str, engine: str, commands: Commands) -> str:
    header = f"[{engine}.checks]\n"
    if tasks.count(header) != 1:
        msg = f"Expected one {header.strip()} section in {TASKS}. Merge named tasks manually."
        raise ValueError(msg)
    content = "".join(
        f'"{key}" = {json.dumps(command)}\n' for key, command in sorted(commands.items())
    )
    updated = tasks.replace(header, header + content, 1)
    expected = tomllib.loads(tasks)
    expected[engine]["checks"].update(commands)
    if tomllib.loads(updated) != expected:
        msg = f"Cannot safely extend custom {TASKS}."
        raise ValueError(msg)
    return updated


def _manifest_area(project: Project, engine: str, section: dict, existing: dict) -> str:
    spec = distributions(project).get(engine)
    if not spec or not existing.get(spec.check):
        return ""
    policy = parse_verification(section)
    name = "require-" + spec.check
    if spec.bound(policy) or any(a.id == name for a in policy.areas):
        return ""
    if not any(spec.check in a.checks for a in policy.areas):
        return ""
    return (
        f'\n[[{engine}-verification.areas]]\nid = "{name}"\n'
        f'paths = ["{spec.manifest}"]\nchecks = ["{spec.check}"]\n'
    )


def _runner_hint(engine: str, command: object) -> str:
    if command and (not isinstance(command, list) or ADAPTER not in command):
        return f"Use the {engine} runner contract to connect adoption checks manually."
    state = "Missing runner" if not command else "A custom launcher"
    return (
        f"{state} disables automatic challenge bindings for {engine}. "
        f"Keep your project's test command in [{engine}] suite in {TASKS}. "
        f"For the generated launcher use [{engine}-verification] in {POLICY} with "
        f"runner = {json.dumps(TASK_RUNNER)} and rerun guard resume --plan. "
        "Include every declared source and test root in type checks."
    )


def _extend(
    project: Project, engine: str, policy: str, tasks: str, warnings: list[str]
) -> tuple[str, str]:
    section = table(tomllib.loads(policy).get(f"{engine}-verification", {}))
    if section.get("runner") != TASK_RUNNER:
        warnings.append(_runner_hint(engine, section.get("runner")))
        return policy, tasks
    settings = table(tomllib.loads(tasks).get(engine, {}))
    adapter.prepare_commands(settings, engine)
    existing = table(settings.get("checks", {}))
    policy += _manifest_area(project, engine, section, existing)
    required = {name for a in project.verification[engine].areas for name in a.checks}
    commands = {**_tools(project, engine, existing, warnings), **_pairs(project, engine, warnings)}
    if rules.BRIDGE not in project.files or read(project.root, rules.BRIDGE) == rules.LAUNCH:
        rules.bind(project, engine, commands, existing)
        trials.bind(project, engine, commands, existing)
        config = table(tomllib.loads(policy).get(engine, {}))
        excludes = exclude_paths(config, DEFAULT_EXCLUDE_PATHS)
        if (
            not config.get("disabled_rules")
            and any(
                name.endswith(SUFFIXES[engine]) and not is_path_excluded(name, excludes)
                for name in project.files
            )
            and "max_function_loc" in config
        ):
            commands["challenge.static"] = rules.command(engine, "challenge.static")
    else:
        warnings.append(f"Preserved custom {rules.BRIDGE}. Cannot attest to its challenges.")
    if automation.LOCAL not in project.files or automation.generated_local(project):
        commands.update(automation.commands(project, engine))
    additions = {}
    for key, command in commands.items():
        if key in existing and existing[key] != command:
            warnings.append(f"Preserved existing {key}. Review its command and coverage.")
            continue
        if key not in existing:
            additions[key] = command
        if key not in required:
            policy += (
                f'\n[[{engine}-verification.areas]]\nid = "require-{key}"\n'
                f'paths = ["."]\nchecks = ["{key}"]\n'
            )
    if additions:
        tasks = _bind(tasks, engine, additions)
    return policy, tasks


def provision(project: Project, changes: Changes) -> None:
    contents = changes.contents
    policy = contents.get(POLICY, read(project.root, POLICY))
    tasks = contents.get(TASKS, read(project.root, TASKS))
    adapter = contents.get(ADAPTER, read(project.root, ADAPTER))
    if not tasks or (adapter != launcher("runner") and not generated_adapter(project.root)):
        changes.warnings.append("Preserved custom runner. Wire required checks manually.")
        return
    for engine in project.engines:
        policy, tasks = _extend(project, engine, policy, tasks, changes.warnings)
        parse_verification(tomllib.loads(policy).get(f"{engine}-verification", {}))
    if rules.BRIDGE in tasks and rules.BRIDGE not in project.files:
        contents[rules.BRIDGE] = rules.LAUNCH
    if rules.BRIDGE in tasks and rules.MANIFEST not in project.files:
        contents[rules.MANIFEST] = rules.template(project.engines)
        changes.warnings.append(
            f"Review commit strategy and duplicate threshold in {rules.MANIFEST}. "
            "Use checks and probes for project commands, api and cli for installed examples."
        )
    if any(
        automation.LOCAL in command
        for engine in project.engines
        for command in table(table(tomllib.loads(tasks).get(engine, {})).get("checks", {})).values()
        if isinstance(command, list)
    ):
        if automation.LOCAL not in project.files or automation.generated_local(project):
            if read(project.root, automation.LOCAL) != automation.template():
                contents[automation.LOCAL] = automation.template()
        else:
            changes.warnings.append("Preserved custom verification/check-local. Review its checks.")
    for path, text in ((POLICY, policy), (TASKS, tasks)):
        if text != read(project.root, path):
            contents[path] = text
