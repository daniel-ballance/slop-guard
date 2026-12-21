"""Detect existing Python coverage and pytest addopts configuration."""

import configparser
import shlex
import tomllib
from dataclasses import dataclass
from typing import Literal

from slop_guard.adoption.inventory import Project, read

CoverageMode = Literal["omit", "bare", "scoped"]

_COVERAGE_SCOPE_KEYS = frozenset({"source", "source_pkgs", "source_dirs", "include"})
_PYTEST_ROOT_TOMLS = ("pytest.toml", ".pytest.toml")
_PYTEST_ROOT_INIS = ("pytest.ini", ".pytest.ini")
_PYTEST_FALLBACK_INIS = (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest"))
_COVERAGE_FALLBACK_INIS = ("setup.cfg", "tox.ini")


@dataclass
class _AddoptsScan:
    scoped: bool = False
    cov_config: bool = False
    bare_cov: bool = False
    no_cov: bool = False


def warn_once(warnings: list[str] | None, message: str) -> None:
    if warnings is not None and message not in warnings:
        warnings.append(message)


def _warn_unscoped(name: str, section: str, warnings: list[str] | None) -> None:
    warn_once(
        warnings,
        f"Preserved bare --cov for {name} [{section}]. Configure source, source_pkgs, "
        "source_dirs, or include so subprocess tests do not record temporary files.",
    )


def _nested_mapping(
    mapping: dict[str, object],
    path: tuple[str, ...],
    warnings: list[str] | None,
    source: str = "pyproject.toml",
) -> tuple[bool, dict[str, object] | None]:
    current: dict[str, object] = mapping
    for index, key in enumerate(path):
        if key not in current:
            return True, None
        value = current[key]
        if not isinstance(value, dict):
            label = ".".join(path[: index + 1])
            warn_once(warnings, f"Invalid [{label}] in {source}; preserving bare --cov.")
            return False, None
        current = value
    return True, current


def _parse_addopts(raw: object, source: str, warnings: list[str] | None) -> list[str] | None:
    if isinstance(raw, str):
        try:
            return shlex.split(raw)
        except ValueError:
            warn_once(
                warnings, f"Could not parse pytest addopts in {source}; preserving bare --cov."
            )
            return None
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return raw
    warn_once(warnings, f"Invalid pytest addopts in {source}; preserving bare --cov.")
    return None


def _has_value(args: list[str], index: int) -> bool:
    return index + 1 < len(args) and not args[index + 1].startswith("-")


def _scan_addopts(args: list[str], state: _AddoptsScan) -> None:
    for index, arg in enumerate(args):
        if arg == "--cov-reset":
            state.scoped = False
            state.bare_cov = False
        elif arg == "--no-cov":
            state.no_cov = True
        elif arg == "--cov=" or (arg == "--cov" and not _has_value(args, index)):
            state.bare_cov = True
        elif arg.startswith("--cov=") or arg == "--cov":
            state.scoped = True
        elif arg == "--cov-config" or arg.startswith("--cov-config="):
            state.cov_config = True


def _read_toml(
    project: Project, name: str, warnings: list[str] | None
) -> tuple[bool, dict[str, object]]:
    try:
        return True, tomllib.loads(read(project.root, name))
    except tomllib.TOMLDecodeError:
        warn_once(warnings, f"Could not parse {name}; preserving bare --cov.")
        return False, {}


def _read_ini(
    project: Project, name: str, warnings: list[str] | None
) -> tuple[bool, configparser.ConfigParser]:
    parser = configparser.ConfigParser(interpolation=None, default_section="\x00")
    try:
        parser.read_string(read(project.root, name), source=name)
    except configparser.Error:
        warn_once(warnings, f"Could not parse {name}; preserving bare --cov.")
        return False, parser
    return True, parser


def _root_pytest_toml_addopts(
    project: Project, warnings: list[str] | None
) -> tuple[bool, list[str] | None]:
    for filename in _PYTEST_ROOT_TOMLS:
        if filename not in project.files:
            continue
        ok, data = _read_toml(project, filename, warnings)
        if not ok:
            return False, None
        ok_sec, section = _nested_mapping(data, ("pytest",), warnings, source=filename)
        if not ok_sec:
            return False, None
        if section is None or "addopts" not in section:
            return True, []
        parsed = _parse_addopts(section["addopts"], f"{filename} [pytest]", warnings)
        return parsed is not None, parsed
    return True, None


def _pyproject_addopts(
    manifest: dict[str, object], warnings: list[str] | None
) -> tuple[bool, list[str] | None]:
    ok_tool, tool = _nested_mapping(manifest, ("tool",), warnings)
    if not ok_tool or tool is None or "pytest" not in tool:
        return ok_tool, None
    ok_pytest, section = _nested_mapping(manifest, ("tool", "pytest"), warnings)
    if not ok_pytest or section is None:
        return False, None
    label = "pyproject.toml [tool.pytest]"
    if "ini_options" in section:
        ok_ini, section = _nested_mapping(manifest, ("tool", "pytest", "ini_options"), warnings)
        if not ok_ini or section is None:
            return False, None
        label = "pyproject.toml [tool.pytest.ini_options]"
    if "addopts" not in section:
        return True, []
    parsed = _parse_addopts(section["addopts"], label, warnings)
    return parsed is not None, parsed


def _root_pytest_ini_addopts(
    project: Project, warnings: list[str] | None
) -> tuple[bool, list[str] | None]:
    for filename in _PYTEST_ROOT_INIS:
        if filename not in project.files:
            continue
        ok, parser = _read_ini(project, filename, warnings)
        if not ok:
            return False, None
        raw = parser.get("pytest", "addopts", fallback=None)
        if raw is None:
            return True, []
        parsed = _parse_addopts(raw, f"{filename} [pytest]", warnings)
        return parsed is not None, parsed
    return True, None


def _fallback_ini_addopts(
    project: Project, warnings: list[str] | None
) -> tuple[bool, list[str], dict[str, configparser.ConfigParser]]:
    inis: dict[str, configparser.ConfigParser] = {}
    for filename, section in _PYTEST_FALLBACK_INIS:
        if filename not in project.files:
            continue
        ok, parser = _read_ini(project, filename, warnings)
        if not ok:
            return False, [], inis
        inis[filename] = parser
        if not parser.has_section(section):
            continue
        raw = parser.get(section, "addopts", fallback=None)
        if raw is None:
            return True, [], inis
        parsed = _parse_addopts(raw, f"{filename} [{section}]", warnings)
        return parsed is not None, parsed or [], inis
    return True, [], inis


def _active_addopts(
    project: Project, manifest: dict[str, object], warnings: list[str] | None
) -> tuple[bool, list[str], dict[str, configparser.ConfigParser]]:
    for loader in (_root_pytest_toml_addopts, _root_pytest_ini_addopts):
        ok, tokens = loader(project, warnings)
        if not ok or tokens is not None:
            return ok, tokens or [], {}
    ok_py, py_tokens = _pyproject_addopts(manifest, warnings)
    if not ok_py or py_tokens is not None:
        return ok_py, py_tokens or [], {}
    return _fallback_ini_addopts(project, warnings)


def _coveragerc_ini_mode(project: Project, warnings: list[str] | None) -> CoverageMode:
    ok, parser = _read_ini(project, ".coveragerc", warnings)
    if not ok:
        return "bare"
    for section in ("coverage:run", "run"):
        if parser.has_section(section):
            if not any(
                parser.get(section, key, fallback="").strip() for key in _COVERAGE_SCOPE_KEYS
            ):
                _warn_unscoped(".coveragerc", section, warnings)
            return "bare"
    return "scoped"


def _coveragerc_toml_mode(project: Project, warnings: list[str] | None) -> CoverageMode:
    ok, data = _read_toml(project, ".coveragerc.toml", warnings)
    if not ok:
        return "bare"
    for path in (("tool", "coverage", "run"), ("run",)):
        ok_sec, section = _nested_mapping(data, path, warnings, ".coveragerc.toml")
        if not ok_sec:
            return "bare"
        if section is not None:
            if not any(bool(section.get(key)) for key in _COVERAGE_SCOPE_KEYS):
                _warn_unscoped(".coveragerc.toml", ".".join(path), warnings)
            return "bare"
    return "scoped"


def _fallback_coverage_ini_mode(
    project: Project,
    inis: dict[str, configparser.ConfigParser],
    name: str,
    warnings: list[str] | None,
) -> CoverageMode | None:
    if name not in project.files:
        return None
    if name in inis:
        parser = inis[name]
    else:
        ok, parser = _read_ini(project, name, warnings)
        if not ok:
            return "bare"
        inis[name] = parser
    if not any(section.startswith("coverage:") for section in parser.sections()):
        return None
    if not parser.has_section("coverage:run"):
        return "scoped"
    if not any(
        parser.get("coverage:run", key, fallback="").strip() for key in _COVERAGE_SCOPE_KEYS
    ):
        _warn_unscoped(name, "coverage:run", warnings)
    return "bare"


def _pyproject_coverage_mode(
    manifest: dict[str, object], warnings: list[str] | None
) -> CoverageMode:
    ok, run_cfg = _nested_mapping(manifest, ("tool", "coverage", "run"), warnings)
    if not ok:
        return "bare"
    if run_cfg is not None and any(bool(run_cfg.get(key)) for key in _COVERAGE_SCOPE_KEYS):
        return "bare"
    return "scoped"


def _coverage_file_mode(
    project: Project,
    manifest: dict[str, object],
    inis: dict[str, configparser.ConfigParser],
    warnings: list[str] | None,
) -> CoverageMode:
    if ".coveragerc" in project.files:
        return _coveragerc_ini_mode(project, warnings)
    if ".coveragerc.toml" in project.files:
        return _coveragerc_toml_mode(project, warnings)
    for name in _COVERAGE_FALLBACK_INIS:
        mode = _fallback_coverage_ini_mode(project, inis, name, warnings)
        if mode is not None:
            return mode
    return _pyproject_coverage_mode(manifest, warnings)


def coverage_mode(project: Project, warnings: list[str] | None = None) -> CoverageMode:
    manifest = project.manifests["python"]
    ok_opts, tokens, inis = _active_addopts(project, manifest, warnings)
    if not ok_opts:
        return "bare"
    scan = _AddoptsScan()
    _scan_addopts(tokens, scan)
    if scan.no_cov:
        warn_once(
            warnings,
            "Pytest addopts sets --no-cov, which disables coverage collection. "
            "Remove --no-cov from pytest addopts.",
        )
    if scan.scoped and not scan.bare_cov and not scan.no_cov:
        return "omit"
    if scan.cov_config:
        warn_once(
            warnings,
            "Preserved bare --cov for pytest addopts --cov-config. Ensure that coverage "
            "config scopes source so subprocess tests do not record temporary files.",
        )
        return "bare"
    if _coverage_file_mode(project, manifest, inis, warnings) == "bare":
        return "bare"
    if scan.bare_cov:
        warn_once(
            warnings,
            "Pytest addopts sets unscoped --cov. Scope --cov=<root> in addopts or configure "
            "[tool.coverage.run] so subprocess tests do not record temporary files.",
        )
    return "scoped"
