"""Choose project-owned checks per engine and role without executing manifest scripts."""

import json
import re
from pathlib import Path

from slop_guard.adoption.catalogue import Args
from slop_guard.adoption.inventory import Project, file_at, read, sources, table
from slop_guard.adoption.stacks import DEFAULTS, MANAGERS
from slop_guard.adoption.tool_specs import (
    FORMATTERS,
    TYPE_CHECKERS,
    Formatter,
    Tool,
    TypeChecker,
    literal,
)
from slop_guard.defaults import PYTHON_TOOL_CONFIGS

type Commands = dict[str, list[str]]


CHECKS = {
    "python": {
        "format": tuple(FORMATTERS["python"].values()),
        "lint": (Tool("ruff", ("ruff", "check", "--no-fix", ".")), Tool("flake8", ("flake8", "."))),
        "imports": (Tool("isort", ("isort", "--check-only", ".")),),
        "types": tuple(TYPE_CHECKERS["python"].values()),
    },
    "ts": {
        "format": tuple(FORMATTERS["ts"].values()),
        "lint": (
            Tool("eslint", ("eslint", "."), (".eslintrc*", "eslint.config.*"), "eslintConfig"),
            Tool("oxlint", ("oxlint", "."), (".oxlintrc*", "oxlint.config.*", "oxlint.json")),
        ),
        "types": tuple(TYPE_CHECKERS["ts"].values()),
    },
}
PREFIX = {engine: list(manager.prefix) for engine, manager in DEFAULTS.items()}
SCRIPT_FLAGS = {
    "oxlint": {"--type-aware", "--deny-warnings"},
    "eslint": {"--max-warnings=0", "--max-warnings"},
}


def _configs(project: Project, engine: str, tool: Tool) -> set[str]:
    manifest = project.manifests[engine]
    if engine == "python":
        found = project.files.intersection(PYTHON_TOOL_CONFIGS.get(tool.package, ()))
        if tool.package in manifest.get("tool", {}):
            found.add("tool." + tool.package)
        return found
    found = {
        path
        for path in project.files
        if "/" not in path
        and any(path.startswith(p[:-1]) if p.endswith("*") else path == p for p in tool.configs)
    }
    if tool.section and tool.section in manifest:
        found.add("package.json#" + tool.section)
    return found


def signals(project: Project, capability: str) -> set[str]:
    found = set()
    if capability not in {"format", "types"}:
        return found
    for engine in project.engines:
        for role, tools in CHECKS[engine].items():
            if ("types" if role == "types" else "format") != capability:
                continue
            for tool in tools:
                found.update(_configs(project, engine, tool))
                if tool.package in project.available[engine]:
                    found.add(tool.package)
    return found


def _unwrapped(engine: str, command: object) -> Args:
    if not isinstance(command, list) or not all(isinstance(a, str) for a in command):
        return ()
    for manager in MANAGERS[engine].values():
        prefix = PREFIX[engine] if manager == DEFAULTS[engine] else list(manager.prefix)
        if command[: len(prefix)] == prefix:
            return tuple(command[len(prefix) :])
    return ()


def type_errors(engine: str, command: list[str]) -> Args:
    args = _unwrapped(engine, command) or tuple(command)
    specs = TYPE_CHECKERS[engine]
    if args and args[0] in specs:
        return specs[args[0]].diagnostics
    return tuple(error for spec in specs.values() for error in spec.diagnostics)


def _read_only(script: object, prefix: Args, *, typecheck: bool) -> Args:
    args = script.split() if isinstance(script, str) and "\n" not in script else []
    if tuple(args[: len(prefix)]) == prefix:
        args = args[len(prefix) :]
    if args and (checker := TYPE_CHECKERS["ts"].get(args[0])):
        return checker.script(tuple(args), typecheck=typecheck)
    if args and (spec := FORMATTERS["ts"].get(args[0])):
        return tuple(args) if spec.accepts(tuple(args)) else ()
    if not args or args[0] not in SCRIPT_FLAGS:
        return ()
    binary, *rest = args
    for i, arg in enumerate(rest):
        if arg == "--max-warnings" and rest[i + 1 : i + 2] != ["0"]:
            return ()
        if arg in SCRIPT_FLAGS[binary]:
            continue
        if not literal(arg):
            return ()
    return tuple(args)


def _scripts(project: Project, engine: str, prefix: Args) -> set[tuple[str, ...]]:
    if engine != "ts":
        return {a[len(prefix) :] for a in project.workflow_commands if a[: len(prefix)] == prefix}
    scripts = table(project.manifests[engine].get("scripts", {}))
    return {
        args
        for key, value in scripts.items()
        if (
            args := _read_only(
                value, prefix, typecheck=key in {"typecheck", "type-check", "check:types"}
            )
        )
    }


def _disabled(project: Project, spec: Formatter) -> bool:
    """Honor an explicit root opt-out. The actual command checks inherited or scoped settings."""
    if not spec.enabled or spec.package not in project.available["ts"]:
        return False
    for path in spec.configs:
        if path not in project.files:
            continue
        text = read(project.root, path)
        string = r'"(?:\\.|[^"\\])*"'
        for syntax in (r"//[^\r\n]*|/\*.*?\*/", r",(?=\s*[}\]])"):
            text = re.sub(
                string + "|" + syntax,
                lambda m: m[0] if m[0].startswith('"') else " ",
                text,
                flags=re.DOTALL,
            )
        try:
            value = json.loads(text)
            for key in spec.enabled.split("."):
                value = table(value).get(key)
        except (ValueError, TypeError):
            return False
        else:
            return value is False
    return False


def _select(
    project: Project, engine: str, role: str, scripts: set[Args], disabled: set[str]
) -> set[Args]:
    available = project.available[engine]
    tools = CHECKS[engine][role]
    if engine == "python":
        scoped = {
            command
            for tool in tools
            if tool.package in available
            for args in scripts
            if (command := tool.scoped(args))
        }
        return scoped or _inferred(project, engine, role, tools)
    direct = {a for a in scripts if any(t.binary == a[0] and t.package in available for t in tools)}
    for spec in FORMATTERS[engine].values():
        if not spec.lint_mode or spec.package not in available:
            continue
        matching = {a for a in scripts if a[0] == spec.binary}
        lint = {a for a in matching if a[1] == spec.lint_mode}
        if role == "format":
            direct -= lint
            if spec.binary in disabled or (matching and matching == lint):
                tools = tuple(t for t in tools if t != spec)
                direct -= matching
        elif role == "lint":
            direct.update(lint)
            if spec.binary in disabled:
                direct.update(a for a in matching if a[1] in spec.combined)
                tools = (
                    *tools,
                    Tool(spec.package, (spec.binary, spec.lint_mode, "."), spec.configs),
                )
    return direct or _inferred(project, engine, role, tools)


def _python_choices(project: Project, choices: list[Tool]) -> list[Tool]:
    sections = project.manifests["python"].get("tool", {})
    specs = FORMATTERS["python"].values()
    explicit = [
        s for s in specs if s.format_section and s.format_section in sections.get(s.package, {})
    ]
    dedicated = [s for s in specs if not s.format_section]
    if explicit:
        return [*explicit, *(s for s in dedicated if s.package in sections)]
    return [
        s for s in dedicated if s.package in project.available["python"] or s.package in sections
    ] or choices


def _inferred(
    project: Project, engine: str, role: str, tools: tuple[Tool, ...]
) -> set[tuple[str, ...]]:
    available = project.available[engine]
    configured = [t for t in tools if _configs(project, engine, t)]
    choices = configured or [t for t in tools if t.package in available]
    if engine == "python" and role == "format":
        choices = _python_choices(project, choices)
    if role == "types" and engine == "ts" and not configured:
        return set()
    if (
        len(choices) == 1
        and isinstance(checker := choices[0], TypeChecker)
        and checker.package in available
    ):
        settings = project.manifests[engine].get("tool", {}).get(checker.package, {})
        if any(key in settings for key in checker.scope_keys):
            return {checker.command[:-1]}
    return {t.command for t in choices if t.package in available}


def _existing(existing: dict, role: str) -> Commands:
    names = {"adoption." + role}
    if role == "lint":
        names = {k for k in existing if k.startswith("lint.") and k != "lint.isort"}
    if role == "imports":
        names = {"lint.isort"}
    return {k: existing[k] for k in sorted(names & existing.keys())}


def _formatter(engine: str, command: object) -> tuple[Formatter, Args] | None:
    args = _unwrapped(engine, command)
    if not args:
        return None
    spec = FORMATTERS[engine].get(args[0])
    if not spec or not spec.accepts(args) or args[1:2] == (spec.lint_mode,):
        return None
    return spec, args


def _combined(engine: str, command: object) -> str:
    if match := _formatter(engine, command):
        spec, args = match
        if args[1] in spec.combined:
            return spec.binary
    return ""


def _separate_linters(options: set[Args], scripts: set[Args]) -> bool:
    names = {a[0] for a in options}
    return len(names) == len(options) and names <= {a[0] for a in scripts}


def commands(project: Project, engine: str, existing: dict, warnings: list[str]) -> Commands:
    result: Commands = {}
    manager = project.manager(engine)
    if not manager:
        return {
            key: cmd for role in CHECKS[engine] for key, cmd in _existing(existing, role).items()
        }
    prefix = manager.prefix
    scripts = _scripts(project, engine, prefix)
    disabled = {s.binary for s in FORMATTERS[engine].values() if _disabled(project, s)}
    for role in CHECKS[engine]:
        options = _select(project, engine, role, scripts, disabled)
        bound = _existing(existing, role)
        if bound:
            result.update(bound)
            if options and not any([*prefix, *opt] in bound.values() for opt in options):
                warnings.append(
                    f"Preserved existing {', '.join(bound)}. Review its command and coverage."
                )
            continue
        if role == "lint" and (combined := _combined(engine, result.get("adoption.format"))):
            options = {a for a in options if a in scripts and a[0] != combined}
        if not options:
            continue
        if role == "lint" and _separate_linters(options, scripts):
            result.update({"lint." + a[0]: [*prefix, *a] for a in sorted(options)})
            continue
        if len(options) > 1:
            names = ", ".join(" ".join(args) for args in sorted(options))
            key = "lint.<name>" if role == "lint" else "adoption." + role
            warnings.append(
                f"Multiple {engine} {role} commands ({names}). "
                f'Set "{key}" in verification/guard-tasks.toml [{engine}.checks].'
            )
            continue
        (args,) = options
        key = "adoption." + role if role in {"format", "types"} else "lint." + args[0]
        result[key] = [*prefix, *args]
    return result


def diagnostics(engine: str, command: object) -> tuple[str, ...]:
    match = _formatter(engine, command)
    return match[0].diagnostics if match else ()


def misformat(project: Project, engine: str, root: Path, command: list[str]) -> str:
    match = _formatter(engine, command)
    if not match:
        msg = "Unsupported format command. Supply a project probe."
        raise ValueError(msg)
    spec, args = match
    paths = spec.paths(args)
    candidates = sources(project, engine)
    for name in candidates:
        if paths and not any(Path(name).is_relative_to(path) for path in paths):
            continue
        path = file_at(root, name)
        if path.is_file():
            sample = (
                "_guard_format=  123" if engine == "python" else "export const guardFormat=  123;"
            )
            with path.open("a", encoding="utf-8") as stream:
                stream.write(f"\n{sample}\n")
            return path.name
    msg = "No production source in the formatter scope. Review adoption.format or supply a probe."
    raise ValueError(msg)
