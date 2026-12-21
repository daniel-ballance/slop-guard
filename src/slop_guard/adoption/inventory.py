"""Collect project facts without importing the project or interpreting its scripts."""

import json
import re
import tomllib
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from slop_guard.adoption.catalogue import Args
from slop_guard.adoption.stacks import Manager, poetry_environment, select
from slop_guard.defaults import DEFAULT_EXCLUDE_PATHS
from slop_guard.discovery import disk_files
from slop_guard.requirements import Verification, parse_verification, with_verification

SUFFIXES = {"python": (".py",), "ts": (".ts", ".tsx", ".mts", ".cts")}
POLICY = "slop-guard.toml"
SCOPE = "verification/scope.toml"
WORKFLOW = ".github/workflows/guard.yml"
PACKAGES = {
    "api": {"fastapi", "flask", "django", "express", "hono", "fastify"},
    "react": {"react"},
    "browser": {"react", "vue", "svelte", "playwright", "@playwright/test"},
    "database": {"psycopg", "prisma", "pg", "sqlalchemy", "alembic", "drizzle-orm"},
    "worker": {"celery", "bullmq", "rq"},
    "agent": {"fastmcp", "pydantic-ai", "mcp", "@modelcontextprotocol/sdk"},
    "cli": {"click", "typer", "textual", "commander"},
    "mobile": {"react-native", "expo"},
    "formal": {"z3-solver", "hypothesis-crosshair"},
}


def file_at(root: Path, name: str) -> Path:
    """Refuse symlinks, including intermediate directories and dangling links."""
    path = root / name
    if path.resolve() != path or path.is_symlink():
        msg = f"Refusing symlink or noncanonical path {name!r}"
        raise ValueError(msg)
    return path


def read(root: Path, name: str) -> str:
    path = file_at(root, name)
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def table(data: object) -> dict[str, object]:
    if not isinstance(data, dict):
        msg = "Expected a mapping."
        raise TypeError(msg)
    return data


def _python_names(*groups: object) -> set[str]:
    return {
        match[0].lower().replace("_", "-")
        for group in groups
        if isinstance(group, list)
        for item in group
        if isinstance(item, str)
        if (match := re.match(r"[\w.-]+", item.strip()))
    }


def _active_groups(groups: dict[str, object], defaults: object) -> set[str]:
    if defaults == "all":
        return set(groups)
    active: set[str] = set()
    pending = list(defaults) if isinstance(defaults, list) else []
    while pending:
        name = pending.pop()
        if not isinstance(name, str) or name in active:
            continue
        active.add(name)
        group = groups.get(name)
        if isinstance(group, list):
            pending.extend(item.get("include-group") for item in group if isinstance(item, dict))
    return active


def _poetry_names(group: object) -> set[str]:
    return {
        name.lower().replace("_", "-")
        for name, value in table(group).items()
        if name != "python" and not (isinstance(value, dict) and value.get("optional"))
    }


def _poetry_groups(poetry: dict) -> set[str]:
    names = _poetry_names(poetry.get("dependencies", {}))
    names.update(_poetry_names(poetry.get("dev-dependencies", {})))
    for group in table(poetry.get("group", {})).values():
        if not table(group).get("optional"):
            names.update(_poetry_names(table(group).get("dependencies", {})))
    return names


def _dependencies(
    py: dict, js: dict, manager: Manager | None
) -> tuple[set[str], dict[str, set[str]]]:
    project = table(py.get("project", {}))
    groups = table(py.get("dependency-groups", {}))
    uv = table(table(py.get("tool", {})).get("uv", {}))
    poetry = manager is not None and manager.name == "poetry"
    selected = _active_groups(groups, uv.get("default-groups", ["dev"]))
    if poetry:
        optional = py.get("tool", {}).get("poetry", {}).get("group", {})
        selected = {k for k in groups if not optional.get(k, {}).get("optional")}
        uv = {}
    python = _python_names(
        project.get("dependencies"), uv.get("dev-dependencies"), *(groups.get(k) for k in selected)
    )
    if poetry:
        python.update(_poetry_groups(py.get("tool", {}).get("poetry", {})))
    js_tools = set(table(js.get("dependencies", {}))) | set(table(js.get("devDependencies", {})))
    extras = _python_names(
        *groups.values(), *table(project.get("optional-dependencies", {})).values()
    )
    tools = python | js_tools | extras | set(table(js.get("peerDependencies", {})))
    return tools, {"python": python, "ts": js_tools}


@dataclass(frozen=True)
class Project:
    root: Path
    engines: tuple[str, ...]
    files: set[str]
    packages: set[str]
    tools: set[str]
    available: dict[str, set[str]]
    manifests: dict[str, dict]
    policy: dict[str, dict[str, object]]
    verification: dict[str, Verification]
    omitted: dict[str, object]
    python_policy: str

    def manager(self, engine: str) -> Manager | None:
        manifest = self.manifests[engine]
        manager = select(engine, self.files, manifest, self.policy.get(engine, {}))
        if manager and manager.name == "poetry":
            return poetry_environment(manager, manifest, self.workflow_commands)
        return manager

    @cached_property
    def workflow_commands(self) -> set[Args]:
        """Literal root commands in workflows that run Python checks."""
        found = set()
        for path in self.files:
            if not re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path):
                continue
            text = read(self.root, path)
            if "working-directory:" in text:
                continue
            for job in re.split(r"(?m)^[ \t]*steps:[ \t]*$", text):
                steps = {
                    tuple(match[1].split())
                    for line in job.splitlines()
                    if (match := re.fullmatch(r"\s*(?:-\s+)?run:\s+(.+)", line))
                }
                if any(args[:2] in {("poetry", "run"), ("uv", "run")} for args in steps):
                    found.update(steps)
        return found


def sources(project: Project, engine: str, *, tests: bool = False) -> dict[str, str]:
    section, default = ("test_roots", "tests") if tests else ("source_roots", "src")
    roots = project.policy.get(engine, {}).get(section, [default])
    if not isinstance(roots, list):
        raise TypeError
    return {
        name: str(root)
        for root in roots
        for name in sorted(project.files)
        if name.endswith(SUFFIXES[engine])
        and not name.endswith(".d.ts")
        and (root in (".", name) or name.startswith(str(root) + "/"))
    }


def _engines(files: set[str], policies: dict[str, object]) -> tuple[str, ...]:
    hints = {
        "python": "pyproject.toml" in files or any(p.endswith((".py", ".pyi")) for p in files),
        "ts": bool(files & {"tsconfig.json", "package.json"})
        or any(p.endswith((".ts", ".mts", ".cts", ".tsx", ".svelte")) for p in files),
    }
    return tuple(key for key, found in hints.items() if key in policies or found)


def python_scripts(py: dict, manager: Manager | None) -> dict:
    poetry = table(table(py.get("tool", {})).get("poetry", {}))
    return {
        **(table(poetry.get("scripts", {})) if manager and manager.name == "poetry" else {}),
        **table(table(py.get("project", {})).get("scripts", {})),
    }


def _packages(
    py: dict, js: dict, tools: set[str], files: set[str], manager: Manager | None
) -> set[str]:
    values = {"core", *(name for name, deps in PACKAGES.items() if deps & tools)}
    if "bin" in js or python_scripts(py, manager):
        values.add("cli")
    if "exports" in js or "main" in js or "build-system" in py:
        values.add("library")
    for prefix, name in (
        ("migrations/", "database"),
        ("src/domain/", "domain"),
        ("verification/manifest.json", "formal"),
        ("Dockerfile", "operations"),
        ("index.html", "browser"),
    ):
        if any(p.startswith(prefix) for p in files):
            values.add(name)
    return values


def inspect_project(root: Path, extra: tuple[str, ...] = ()) -> Project:
    files = set(disk_files(root, tuple(p for p in DEFAULT_EXCLUDE_PATHS if p != "migrations")))
    py = tomllib.loads(read(root, "pyproject.toml"))
    js = table(json.loads(read(root, "package.json") or "{}"))
    shared = tomllib.loads(read(root, POLICY))
    tool = table(py.get("tool", {}))
    scope = tomllib.loads(read(root, SCOPE))
    if scope.keys() - {"packages", "out_of_scope"}:
        msg = "Only packages and out_of_scope are allowed in verification/scope.toml."
        raise ValueError(msg)
    packages = scope.get("packages", [])
    if not isinstance(packages, list) or not all(isinstance(p, str) for p in packages):
        msg = "Expected packages to be an array of names."
        raise ValueError(msg)
    embedded = "slop-guard" in tool and "python" not in shared
    engines = _engines(files, shared)
    policies = {}
    verification = {}
    for engine in engines:
        parent, key = (tool, "slop-guard") if engine == "python" and embedded else (shared, engine)
        if key in parent:
            policies[engine] = table(parent[key])
        section = with_verification(policies.get(engine, {}), parent, key)
        verification[engine] = parse_verification(section.get("verification", {}))
    manager = select("python", files, py, policies.get("python", {}))
    tools, available = _dependencies(py, js, manager)
    selected = _packages(py, js, tools, files, manager) | set(extra) | set(packages) | set(engines)
    if any(policy.get("domain_paths") for policy in policies.values()):
        selected.add("domain")
    return Project(
        root,
        engines,
        files,
        selected,
        tools,
        available,
        {"python": py, "ts": js},
        policies,
        verification,
        table(scope.get("out_of_scope", {})),
        "pyproject.toml" if embedded else POLICY,
    )
