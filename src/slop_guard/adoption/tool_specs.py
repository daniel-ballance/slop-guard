"""Read the pinned scanner's tool definitions. Project files never extend this registry."""

import re
from dataclasses import dataclass
from pathlib import Path

from slop_guard.adoption.catalogue import Args, catalogue, fields, packaged


@dataclass(frozen=True)
class Tool:
    package: str
    command: Args
    configs: Args = ()
    section: str = ""

    def scoped(self, args: Args) -> Args:
        if self.command[-1] != ".":
            return ()
        mode = self.command[:-1]
        short = tuple(a for a in mode if a not in {"--no-fix", "--show-error-codes"})
        start = len(mode) if args[: len(mode)] == mode else len(short)
        paths = args[start:]
        if args[:start] not in (mode, short) or not paths or not all(literal(p) for p in paths):
            return ()
        return (*mode, *paths)

    @property
    def binary(self) -> str:
        return self.command[0]


def literal(arg: str) -> bool:
    return bool(re.fullmatch(r"[\w.][\w./-]*", arg)) and ".." not in arg.split("/")


@dataclass(frozen=True, kw_only=True)
class Formatter(Tool):
    diagnostics: Args
    format_section: str = ""
    check_flags: Args = ()
    flags: Args = ()
    modes: Args = ()
    combined: Args = ()
    lint_mode: str = ""
    enabled: str = ""

    def accepts(self, args: Args) -> bool:
        if not args or args[0] != self.binary:
            return False
        if self.modes:
            if not args[1:] or args[1] not in (*self.modes, self.lint_mode):
                return False
        elif self.check_flags:
            if not set(self.check_flags).intersection(args):
                return False
        else:
            return args == self.command or self.scoped(args) == args
        return all(literal(arg) or arg in self.flags + self.check_flags for arg in args[1:])

    def paths(self, args: Args) -> list[Path]:
        if not self.modes and not self.check_flags:
            return [Path(arg) for arg in args[len(self.command) - 1 :]]
        start = 2 if self.modes else 1
        return [Path(arg) for arg in args[start:] if literal(arg)]


@dataclass(frozen=True, kw_only=True)
class TypeChecker(Tool):
    diagnostics: Args
    scope_keys: Args = ()
    project_flags: Args = ()

    def script(self, args: Args, *, typecheck: bool) -> Args:
        if args == self.command:
            return args
        if not self.project_flags or args[:1] != (self.binary,):
            return ()
        flags = self.command[1:]
        rest = args[1:]
        if rest[: len(flags)] == flags:
            project = rest[len(flags) :]
        elif rest[-len(flags) :] == flags:
            project = rest[: -len(flags)]
        elif typecheck:
            project = rest
            args += flags
        else:
            return ()
        match project:
            case (flag, path) if flag in self.project_flags and literal(path):
                return args
            case _:
                return ()


def load_types(text: str) -> dict[str, dict[str, TypeChecker]]:
    result = {}
    for engine, group in catalogue(text, "types").items():
        specs = {}
        for package, raw in group.items():
            values = fields(
                raw,
                strings=set(),
                required={"command", "diagnostics"},
                arrays={"command", "diagnostics", "configs", "scope_keys", "project_flags"},
            )
            spec = TypeChecker(package, **values)
            if not package or spec.binary in specs or (spec.project_flags and not spec.command[1:]):
                msg = f"Inconsistent type checker definition for {package!r}"
                raise ValueError(msg)
            specs[spec.binary] = spec
        result[engine] = specs
    return result


def _parse(engine: str, package: str, raw: object) -> Formatter:
    strings = {"format_section"} if engine == "python" else {"section", "enabled", "lint_mode"}
    arrays = {"command", "diagnostics"}
    if engine == "ts":
        arrays.update({"configs", "check_flags", "flags", "modes", "combined"})
    try:
        spec = Formatter(
            package,
            **fields(raw, strings=strings, arrays=arrays, required={"command", "diagnostics"}),
        )
    except (ValueError, TypeError) as exc:
        msg = f"Invalid {engine} formatter fields for {package!r}"
        raise ValueError(msg) from exc
    if (
        not package.strip()
        or not re.fullmatch(r"[\w][\w.-]*", spec.binary)
        or not spec.command[1:]
        or spec.command[1] == spec.lint_mode
        or not spec.accepts(spec.command)
        or (engine == "ts" and bool(spec.modes) == bool(spec.check_flags))
        or not set(spec.combined) <= set(spec.modes)
        or spec.lint_mode in spec.modes
        or bool(spec.lint_mode) != bool(spec.enabled)
        or (spec.lint_mode and not (spec.modes and spec.configs))
        or any(not flag.startswith("-") for flag in spec.flags + spec.check_flags)
    ):
        msg = f"Inconsistent {engine} formatter definition for {package!r}"
        raise ValueError(msg)
    return spec


def load_formatters(text: str) -> dict[str, dict[str, Formatter]]:
    data = catalogue(text, "format")
    result: dict[str, dict[str, Formatter]] = {}
    for engine, packages in data.items():
        specs = [_parse(engine, name, raw) for name, raw in packages.items()]
        result[engine] = {spec.binary: spec for spec in specs}
        if not specs or len(specs) != len(result[engine]):
            msg = f"Expected nonempty, distinct {engine} formatter commands."
            raise ValueError(msg)
    return result


FORMATTERS = load_formatters(packaged("formatters"))
TYPE_CHECKERS = load_types(packaged("type_checkers"))
