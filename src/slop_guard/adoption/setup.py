"""Preview all edits before creating files or extending existing policy."""

import hashlib
import json
import os
import shlex
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from slop_guard.adoption import coverage_migrate as cov_migrate
from slop_guard.adoption import coverage_scope as cov
from slop_guard.adoption import inventory
from slop_guard.adoption.adapter import TASKS, valid_argument
from slop_guard.adoption.cli_coverage import subprocess_coverage
from slop_guard.adoption.engines import invoke
from slop_guard.adoption.guidance import agents_instructions
from slop_guard.adoption.interfaces import CONSUMER, Distribution, distributions
from slop_guard.adoption.inventory import POLICY, WORKFLOW, Project, file_at, read, table
from slop_guard.adoption.runtime import launcher
from slop_guard.adoption.stacks import measured
from slop_guard.adoption.workflow import github, owners
from slop_guard.defaults import ROOT_TOOL_CONFIGS


@dataclass(frozen=True)
class Options:
    profile: str = "strict"
    github: bool = False
    owner: str | None = None
    upgrade: bool = False
    starter: bool = False
    agents: bool = False
    tasks: bool = False
    base: str = "origin/main"


@dataclass
class Changes:
    contents: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _runner(
    project: Project,
    engine: str,
    *,
    starter: bool,
    warnings: list[str] | None = None,
    roots: object = None,
) -> list[str]:
    manager = project.manager(engine)
    suite = measured(engine, project.available[engine])
    if not manager or not suite or (not starter and manager.lock not in project.files):
        return []
    command = suite.run(manager, table(project.manifests[engine].get("scripts", {})))
    return cov.scope_python(project, command, warnings, roots) if engine == "python" else command


def _preview(project: Project, engine: str, profile: str, warnings: list[str]) -> str:
    code, report = invoke(engine, project.root, "init", "--dry-run", "--profile", profile)
    if code:
        raise ValueError(str(report.get("error")))
    actions = report["actions"]
    if not isinstance(actions, list):
        msg = f"Invalid {engine} init response."
        raise TypeError(msg)
    if not actions:
        return ""
    if isinstance(notes := report.get("warnings", []), list):
        warnings.extend(str(note) for note in notes if str(note).startswith("No sources found"))
    action = table(actions[0])
    if "allowed_pytest_hooks" in action:
        warnings.append(f"Review allowed pytest hooks {action['allowed_pytest_hooks']}.")
    content = str(action["content"])
    if engine == "ts" and 'authoritative_lockfile = "pnpm-lock.yaml"' in content:
        manager = project.manager(engine)
        authority = f'authoritative_lockfile = "{manager.lock}"' if manager else ""
        content = content.replace('authoritative_lockfile = "pnpm-lock.yaml"', authority)
        warnings.append("Review [ts].authoritative_lockfile before using multiple lockfiles.")
    section = tomllib.loads(content).get(engine, {})
    configs = set(section.get("extra_allowed_tool_configs", []))
    configs.update(ROOT_TOOL_CONFIGS.intersection(section.get("allowed_tool_configs", [])))
    if configs:
        warnings.append(
            f"Review {engine} tool configs proposed for inclusion — {', '.join(sorted(configs))}."
        )
    return content


ADAPTER = "verification/run-guard"
PREVIOUS_ADAPTER = "7b999b34d8d10f153f15cb5e767e1a3ddb1077c4d8e1a2accd9c0587d831ddef"
LEGACY_ADAPTER = "a0c44d409bb7104a3903188d7ab04a0a3cf3b9b40bab0e67aee6a51713d28a99"
TASK_RUNNER = ["uv", "run", "--no-project", "--python", "3.12", "python", "-I", ADAPTER]


def _task_file(runners: dict[str, list[str]], specs: dict[str, Distribution]) -> str:
    return "\n".join(
        f"[{engine}]\nsuite = {json.dumps(suite)}\n\n[{engine}.checks]\n"
        f"{specs[engine].task() if engine in specs else ''}\n[{engine}.reports]\n"
        for engine, suite in runners.items()
    )


def generated_adapter(root: Path) -> bool:
    original = read(root, ADAPTER)
    return original == launcher("runner") or hashlib.sha256(original.encode()).hexdigest() in {
        PREVIOUS_ADAPTER,
        "efe98611bab74a05b20f743cf6780c955c98e2c8020ddd0a49f6924a2a7fbdfc",
        "07ba3addc38127b14e6901b07f26ab3290d632413e75f76a92524131d96249a8",
        LEGACY_ADAPTER,
        "edfd266f81452d15c2ace0102bd4d54e343558bb57023288b9c04af972922b32",
        "b3be9923489f3e0950373e08c0b7b569cd86be96c57798122f3c61325a0d5cab",
    }


def _suites(
    project: Project, options: Options, changes: Changes, roots: object = None
) -> dict[str, list[str]]:
    runners = {
        e: _runner(project, e, starter=options.starter, warnings=changes.warnings, roots=roots)
        for e in project.engines
    }
    for engine, suite in runners.items():
        if project.verification[engine].runner:
            continue
        manager = project.manager(engine)
        if manager and "--extras" in manager.install:
            changes.warnings.append(
                f"Review the Poetry extra used by CI and probes. Run {shlex.join(manager.install)}."
            )
        if not suite and options.tasks:
            if generated_adapter(project.root):
                config = tomllib.loads(read(project.root, TASKS))
                command = table(config.get(engine, {})).get("suite")
                if isinstance(command, list) and command and all(map(valid_argument, command)):
                    runners[engine] = command
                    continue
            changes.warnings.append(
                f"Keep your lock. Set [{engine}] suite and frozen prepare in {TASKS}. "
                "Emit JUnit and LCOV, then run guard resume. See ADAPTERS.md for PDM and Yarn."
            )
    return runners


def _reconcile_file(
    project: Project, name: str, proposal: cov_migrate.TaskProposal, warnings: list[str]
) -> tuple[bool, str | None]:
    if name not in project.files:
        return True, proposal.proposed
    original = read(project.root, name)
    if name == TASKS:
        return cov_migrate.reconcile_tasks(project, original, proposal, warnings)
    if original == proposal.proposed:
        return True, None
    consumer_hash = "f6e0b76f29a1f5716247f9a8d41473778a564d34216463becb2faed79d701e66"
    replaceable = (name == ADAPTER and generated_adapter(project.root)) or (
        name == CONSUMER and hashlib.sha256(original.encode()).hexdigest() == consumer_hash
    )
    return (True, proposal.proposed) if replaceable else (False, None)


def _tasks(
    project: Project,
    options: Options,
    changes: Changes,
    specs: dict[str, Distribution],
    roots: object = None,
) -> dict[str, list[str]]:
    runners = _suites(project, options, changes, roots)
    if not options.tasks and not specs:
        cov_migrate.migrate_existing_tasks(
            project, TASK_RUNNER, changes.contents, changes.warnings, roots
        )
        return runners
    base_tasks = _task_file(runners, {})
    proposed = {ADAPTER: launcher("runner"), TASKS: _task_file(runners, specs)}
    if specs:
        proposed[CONSUMER] = launcher("installed")
    edits = {}
    for name, data in proposed.items():
        ok, updated = _reconcile_file(
            project, name, cov_migrate.TaskProposal(data, base_tasks, roots), changes.warnings
        )
        if not ok:
            changes.warnings.append(f"Preserved custom {name}. Review the proposed bindings.")
            specs.clear()
            return {engine: [] for engine in project.engines}
        if updated is not None:
            edits[name] = updated
    changes.contents.update(edits)
    if edits:
        changes.warnings.append(
            f"Review named checks in {TASKS}. Run only in an isolated project job."
        )
    return {key: TASK_RUNNER if suite else [] for key, suite in runners.items()}


def _can_extend(project: Project, engine: str, original: str) -> bool:
    if engine == "python" and project.python_policy != POLICY:
        return False
    if "verification" in project.policy.get(engine, {}) or project.verification[engine].runner:
        return False
    try:
        tomllib.loads(original + f"\n[{engine}-verification]\n")
    except tomllib.TOMLDecodeError:
        return False
    return True


def _compatible(project: Project, original: str, changes: Changes) -> dict[str, Distribution]:
    result = {}
    for engine, spec in distributions(project).items():
        policy = project.verification[engine]
        compatible = _can_extend(project, engine, original) or (
            policy.runner == tuple(TASK_RUNNER)
            and (engine != "python" or project.python_policy == POLICY)
        )
        if compatible and _runner(project, engine, starter=False):
            result[engine] = spec
        elif not spec.bound(policy):
            changes.warnings.append(spec.guidance(policy))
    return result


def _installed(project: Project, spec: Distribution, content: str, changes: Changes) -> str:
    engine = spec.engine
    if any(area.id == "installed" for area in project.verification[engine].areas):
        return ""
    settings = tomllib.loads(content)[engine]
    roots = settings.get("source_roots", ["src"])
    if spec.commands and engine == "python":
        changes.contents.update(subprocess_coverage(project, spec.commands, changes.warnings))
    changes.warnings.append(
        f"Check {spec.check} installs the artifact in a temporary consumer. Review import names "
        "and --help behaviour, add product assertions and test a broken package in a copy."
    )
    return spec.area(roots)


def _configure(project: Project, options: Options, changes: Changes) -> set[str]:
    ready = set()
    original = content = read(project.root, POLICY)
    previews = {
        engine: _preview(project, engine, options.profile, changes.warnings)
        for engine in project.engines
    }
    roots = cov.preview_roots(previews.get("python", ""))
    specs = _compatible(project, original, changes)
    runners = _tasks(project, options, changes, specs, roots)
    for engine in project.engines:
        addition = previews[engine]
        runner = runners[engine]
        connect = bool(runner) and (bool(addition) or _can_extend(project, engine, original))
        if connect:
            addition = (
                f"[{engine}-verification]\nrunner = {json.dumps(runner)}\nmin_tests = 1\n"
                + addition
            )
            changes.warnings.append(f"Review {engine} and raise min_tests to the observed floor.")
        if project.verification[engine].runner or connect:
            ready.add(engine)
        else:
            changes.warnings.append(
                f"Configure the {engine} runner. CI covers static checks only for this engine."
            )
        if addition:
            content += ("\n\n" if content else "") + addition.lstrip("\n")
        if engine in specs and engine in ready:
            content += _installed(project, specs[engine], content, changes)
    content = cov_migrate.migrate_inline_runner(project, content, changes.warnings, roots)
    if content != original:
        tomllib.loads(content)
        changes.contents[POLICY] = content
    return ready


def propose(project: Project, options: Options) -> Changes:
    if not project.engines:
        msg = "No supported sources or manifest. Use guard new to start a project."
        raise ValueError(msg)
    changes = Changes(warnings=inventory.excluded_engine_notes(project))
    ready = _configure(project, options, changes)
    if options.agents and "AGENTS.md" not in project.files:
        changes.contents["AGENTS.md"] = agents_instructions(
            options.base, TASK_RUNNER, complete=ready == set(project.engines)
        )
    if options.github or (options.upgrade and WORKFLOW in project.files):
        pin = os.environ.get("SLOP_GUARD_PIN", "")
        changes.contents.update(
            github(project, pin, ready, changes.warnings, upgrade=options.upgrade)
        )
        if options.owner is not None:
            changes.contents.update(owners(project, options.owner, changes.warnings))
        else:
            changes.warnings.append("Review CODEOWNERS or supply --owner @org/team.")
    return changes


def apply(root: Path, changes: Changes, *, preview: bool) -> list[dict[str, str]]:
    actions = []
    for name, content in changes.contents.items():
        path = file_at(root, name)
        if path.exists() and not path.is_file():
            msg = f"Expected a regular file at {name!r}"
            raise ValueError(msg)
        actions.append(
            {"path": name, "kind": "update" if path.exists() else "create", "content": content}
        )
    if not preview:
        for action in actions:
            path = file_at(root, action["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            data = action.pop("content")
            if action["kind"] == "create":
                with path.open("x", encoding="utf-8") as stream:
                    stream.write(data)
            else:
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                    tmp.write(data.encode())
                Path(tmp.name).chmod(path.stat().st_mode & 0o777)
                Path(tmp.name).replace(path)
    return actions
