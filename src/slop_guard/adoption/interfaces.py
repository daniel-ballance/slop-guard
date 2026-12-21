"""Discover declared distribution entry points and bind their checks to the original names."""

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from typing import TypedDict

from slop_guard.adoption.engines import Reports
from slop_guard.adoption.inventory import Project, python_scripts, read, table
from slop_guard.adoption.stacks import DEFAULTS, Manager
from slop_guard.requirements import Verification

CONSUMER = "verification/check-installed"


@dataclass(frozen=True)
class Distribution:
    engine: str
    imports: tuple[str, ...]
    commands: tuple[str, ...]
    manager: Manager | None = None

    @property
    def contract(self) -> str:
        return json.dumps([self.engine, self.imports, self.commands], ensure_ascii=False)

    @property
    def check(self) -> str:
        digest = hashlib.sha256(self.contract.encode()).hexdigest()[:12]
        return f"installed.{self.engine}.{digest}"

    @property
    def manifest(self) -> str:
        return "pyproject.toml" if self.engine == "python" else "package.json"

    def bound(self, policy: Verification) -> bool:
        return bool(policy.runner) and any(
            self.check in area.checks and {self.manifest, "."}.intersection(area.paths)
            for area in policy.areas
        )

    def guidance(self, policy: Verification) -> str:
        for area in policy.areas:
            if policy.runner and self.check in area.checks:
                return (
                    f'Add "{self.manifest}" to paths in [{self.engine}-verification] '
                    f'area "{area.id}" for {self.check}. Keep the existing source paths.'
                )
        return (
            f"Bind {self.check} in the {self.engine} runner for {self.contract}. "
            f'Require it in a verification area with paths including "{self.manifest}". '
            "Run the installed artifact in a clean consumer and report that exact case."
        )

    def task(self) -> str:
        manager = self.manager or DEFAULTS[self.engine]
        prefix = (
            manager.prefix
            if self.engine == "python"
            else ("uv", "run", "--no-project", "--python", "3.12")
        )
        command = [*prefix, "python", "-I", CONSUMER, self.contract]
        return f'"{self.check}" = {json.dumps(command, ensure_ascii=False)}\n'

    def area(self, roots: list[str]) -> str:
        lock = (self.manager or DEFAULTS[self.engine]).lock
        paths = list(dict.fromkeys([self.manifest, lock, "verification", *roots]))
        return (
            f'\n[[{self.engine}-verification.areas]]\nid = "installed"\n'
            f'paths = {json.dumps(paths, ensure_ascii=False)}\nchecks = ["{self.check}"]\n'
        )


class InterfaceStatus(TypedDict):
    engine: str
    check: str
    names: list[str]
    required: bool
    verified: bool
    guidance: str


def _python(project: Project) -> Distribution:
    py = tomllib.loads(read(project.root, "pyproject.toml"))
    poetry = table(table(py.get("tool", {})).get("poetry", {}))
    manager = project.manager("python")
    metadata = dict(poetry) if manager and manager.name == "poetry" else {}
    metadata.update(table(py.get("project", {})))
    scripts = python_scripts(py, manager)
    imports = set()
    declared = metadata.get("import-names")
    if isinstance(declared, list):
        imports.update(str(name).split(";")[0].strip() for name in declared)
    elif (
        "build-system" in py and metadata.get("name") and metadata.get("package-mode") is not False
    ):
        name = re.sub(r"[-.]+", "_", str(metadata["name"]))
        modules = {str(value).split(".")[0].split(":")[0] for value in scripts.values()}
        if modules and not any(
            path in project.files for path in (f"src/{name}/__init__.py", f"{name}/__init__.py")
        ):
            imports.update(modules)
        else:
            imports.add(name)
    return Distribution("python", tuple(sorted(imports)), tuple(sorted(scripts)), manager)


def _typescript(project: Project) -> Distribution:
    js = table(json.loads(read(project.root, "package.json") or "{}"))
    name = str(js.get("name") or "")
    commands = js.get("bin", {})
    bins = (
        [name.rsplit("/", maxsplit=1)[-1]] if isinstance(commands, str) else sorted(table(commands))
    )
    imports = []
    if name and ("exports" in js or "main" in js):
        exports = js.get("exports")
        keys = [key for key in exports if key.startswith(".")] if isinstance(exports, dict) else []
        imports = [
            name + key[1:] for key in keys or ["."] if "*" not in key and not key.endswith(".json")
        ]
    return Distribution("ts", tuple(sorted(imports)), tuple(bins), project.manager("ts"))


def distributions(project: Project) -> dict[str, Distribution]:
    result = {}
    for engine in project.engines:
        spec = _python(project) if engine == "python" else _typescript(project)
        if spec.commands or spec.imports:
            result[engine] = spec
    return result


def _reported(report: dict[str, object], check: str) -> bool:
    if report.get("ok") is not True:
        return False
    plan = table(report.get("plan", {}))
    required = plan.get("checks", [])
    observed = table(report.get("observed", {}))
    cases = table(observed.get("checks", {})).get("cases", [])
    return (
        isinstance(required, list)
        and check in required
        and isinstance(cases, list)
        and check in cases
    )


def interfaces(project: Project, reports: Reports) -> list[InterfaceStatus]:
    result: list[InterfaceStatus] = []
    for engine, spec in distributions(project).items():
        policy = project.verification[engine]
        required = spec.bound(policy)
        verified = required and _reported(reports.get(engine, {}), spec.check)
        guidance = (
            spec.guidance(policy)
            if not required
            else (
                f"Run full verification and replay. Require one passing {spec.check} in checks.xml "
                f"after testing the installed {spec.manifest} artifact."
            )
        )
        result.append(
            {
                "engine": engine,
                "check": spec.check,
                "names": [*("import " + i for i in spec.imports), *spec.commands],
                "required": required,
                "verified": verified,
                "guidance": "" if verified else guidance,
            }
        )
    return result
