"""Select project environments and measured suites without running package managers."""

import re
from dataclasses import dataclass, replace

from slop_guard.adoption.catalogue import Args, catalogue, fields, packaged


@dataclass(frozen=True)
class Manager:
    name: str
    lock: str
    prefix: Args
    check: Args
    create: Args
    stale: str
    install: Args = ()
    prepare: Args = ()
    bootstrap: Args = ()
    sync: Args = ()
    test_script: Args = ()


@dataclass(frozen=True)
class Suite:
    package: str
    coverage: Args
    command: Args
    script: Args = ()
    coverage_alias: str = ""

    def run(self, manager: Manager, scripts: dict) -> list[str]:
        if not manager.test_script or "test" not in scripts:
            return [*manager.prefix, *self.command]
        test = scripts["test"]
        simple = " ".join(self.script)
        options = self.command[len(self.script) :]
        if self.coverage_alias and test == f"{simple} {self.coverage_alias}":
            options = options[1:]
        elif not self.script or test != simple:
            return []
        return [*manager.test_script, *options]


def load_managers(text: str) -> dict[str, dict[str, Manager]]:
    result: dict[str, dict[str, Manager]] = {}
    for engine, group in catalogue(text, "supply").items():
        managers = {}
        for name, raw in group.items():
            values = fields(
                raw,
                strings={"lock", "stale"},
                required={"lock", "prefix", "check", "create", "stale"},
                arrays={
                    "prefix",
                    "check",
                    "create",
                    "install",
                    "prepare",
                    "bootstrap",
                    "sync",
                    "test_script",
                },
            )
            spec = Manager(name, **values)
            if (
                not name
                or spec.prefix[0] != name
                or not re.fullmatch(r"[\w][\w.-]*", spec.lock)
                or spec.lock in {manager.lock for manager in managers.values()}
                or any(cmd[0] != name for cmd in (spec.create, spec.check))
            ):
                msg = f"Inconsistent package manager {name!r}"
                raise ValueError(msg)
            managers[name] = spec
        result[engine] = managers
    return result


def load_suites(text: str) -> dict[str, tuple[Suite, ...]]:
    result = {}
    for engine, group in catalogue(text, "junit").items():
        suites = []
        for package, raw in group.items():
            spec = Suite(
                package,
                **fields(
                    raw,
                    strings={"coverage_alias"},
                    arrays={"command", "coverage", "script"},
                    required={"command", "coverage"},
                ),
            )
            if (
                not package.strip()
                or spec.command[0] != package
                or spec.command[: len(spec.script)] != spec.script
                or not any("{evidence}/junit.xml" in arg for arg in spec.command)
                or not any("lcov" in arg for arg in spec.command)
            ):
                msg = f"Expected JUnit and LCOV output for {package!r}"
                raise ValueError(msg)
            suites.append(spec)
        result[engine] = tuple(suites)
    return result


MANAGERS = load_managers(packaged("managers"))
SUITES = load_suites(packaged("suites"))
DEFAULTS = {"python": MANAGERS["python"]["uv"], "ts": MANAGERS["ts"]["pnpm"]}


def select(engine: str, files: set[str], manifest: dict, policy: dict) -> Manager | None:
    managers = MANAGERS[engine]
    locked = [m for m in managers.values() if m.lock in files]
    if engine == "ts":
        return _node(files, manifest, policy, locked)
    if files & {"pdm.lock", "Pipfile.lock"}:
        return None
    if locked:
        return locked[0] if len(locked) == 1 else None
    return managers["poetry"] if "poetry" in manifest.get("tool", {}) else DEFAULTS[engine]


def _node(files: set[str], manifest: dict, policy: dict, locked: list[Manager]) -> Manager | None:
    managers = MANAGERS["ts"]
    if authority := policy.get("authoritative_lockfile"):
        return next((m for m in locked if m.lock == authority), None)
    if files & {"yarn.lock", "bun.lock", "bun.lockb", "npm-shrinkwrap.json"}:
        return None
    declared = manifest.get("packageManager")
    if isinstance(declared, str) and declared:
        choice = managers.get(declared.partition("@")[0])
        return choice if not locked or choice in locked else None
    if locked:
        return locked[0] if len(locked) == 1 else None
    return DEFAULTS["ts"]


def measured(engine: str, available: set[str]) -> Suite | None:
    candidates = [s for s in SUITES[engine] if {s.package, *s.coverage} <= available]
    return candidates[0] if len(candidates) == 1 else None


def poetry_environment(manager: Manager, manifest: dict, commands: set[Args]) -> Manager:
    """Keep a shared, declared extra from literal Poetry installs in verification workflows."""
    installs = {args[2:] for args in commands if args[:2] == ("poetry", "install")}
    extras = set()
    for args in installs:
        match args:
            case ("--extras", name) | ("--extras", name, "--with", _):
                extras.add(name)
            case _:
                return manager
    if len(extras) != 1:
        return manager
    (name,) = extras
    poetry = manifest.get("tool", {}).get("poetry", {})
    declared = set(poetry.get("extras", {})) | set(
        manifest.get("project", {}).get("optional-dependencies", {})
    )
    if name not in declared or not re.fullmatch(r"[\w][\w.-]*", name):
        return manager
    install = (*manager.install, "--extras", name)
    return replace(manager, install=install, prepare=install)
