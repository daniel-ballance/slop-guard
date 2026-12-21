"""Detect existing Python coverage and pytest addopts configuration."""

import configparser
import shlex
from dataclasses import dataclass
from typing import Literal

from slop_guard.adoption.inventory import Project, read

CoverageMode = Literal["omit", "bare", "scoped"]

_COVERAGE_SCOPE_KEYS = frozenset({"source", "source_pkgs", "source_dirs", "include"})
_PYTEST_ROOT_INIS = ("pytest.ini", ".pytest.ini")
_PYTEST_FALLBACK_INIS = (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest"))
_COVERAGE_INI_SECTIONS = (
    (".coveragerc", "run"),
    (".coveragerc", "coverage:run"),
    ("setup.cfg", "coverage:run"),
    ("tox.ini", "coverage:run"),
)


@dataclass
class _AddoptsScan:
    scoped: bool = False
    cov_config: bool = False
    bare_cov: bool = False


def warn_once(warnings: list[str] | None, message: str) -> None:
    if warnings is not None and message not in warnings:
        warnings.append(message)


def _nested_mapping(
    mapping: dict[str, object], path: tuple[str, ...], warnings: list[str] | None
) -> tuple[bool, dict[str, object]]:
    current: dict[str, object] = mapping
    for index, key in enumerate(path):
        if key not in current:
            return True, {}
        value = current[key]
        if not isinstance(value, dict):
            label = ".".join(path[: index + 1])
            warn_once(warnings, f"Invalid [{label}] in pyproject.toml; preserving bare --cov.")
            return False, {}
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


def _scan_addopts(args: list[str], state: _AddoptsScan) -> None:
    for index, arg in enumerate(args):
        if arg.startswith("--cov=") and len(arg) > len("--cov="):
            state.scoped = True
            return
        if arg == "--cov":
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                state.scoped = True
                return
            state.bare_cov = True
        elif arg == "--cov-config" or arg.startswith("--cov-config="):
            state.cov_config = True


def _read_ini(
    project: Project, name: str, warnings: list[str] | None
) -> tuple[bool, configparser.ConfigParser]:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(read(project.root, name), source=name)
    except configparser.Error:
        warn_once(warnings, f"Could not parse {name}; preserving bare --cov.")
        return False, parser
    return True, parser


def _pyproject_addopts(
    manifest: dict[str, object], warnings: list[str] | None
) -> tuple[bool, list[str] | None]:
    ok_tool, tool = _nested_mapping(manifest, ("tool",), warnings)
    if not ok_tool or "pytest" not in tool:
        return ok_tool, None
    ok_pytest, section = _nested_mapping(manifest, ("tool", "pytest"), warnings)
    if not ok_pytest:
        return False, None
    label = "pyproject.toml [tool.pytest]"
    if "ini_options" in section:
        ok_ini, section = _nested_mapping(manifest, ("tool", "pytest", "ini_options"), warnings)
        if not ok_ini:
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
    ok_root, root_tokens = _root_pytest_ini_addopts(project, warnings)
    if not ok_root or root_tokens is not None:
        return ok_root, root_tokens or [], {}
    ok_py, py_tokens = _pyproject_addopts(manifest, warnings)
    if not ok_py or py_tokens is not None:
        return ok_py, py_tokens or [], {}
    return _fallback_ini_addopts(project, warnings)


def _has_coverage_run_scope(
    manifest: dict[str, object], warnings: list[str] | None
) -> tuple[bool, bool]:
    ok, run_cfg = _nested_mapping(manifest, ("tool", "coverage", "run"), warnings)
    if not ok:
        return False, False
    return True, any(bool(run_cfg.get(key)) for key in _COVERAGE_SCOPE_KEYS)


def _ini_section_scope(
    project: Project,
    inis: dict[str, configparser.ConfigParser],
    name: str,
    section: str,
    warnings: list[str] | None,
) -> tuple[bool, bool]:
    if name not in project.files:
        return True, False
    if name in inis:
        parser = inis[name]
    else:
        ok, parser = _read_ini(project, name, warnings)
        if not ok:
            return False, False
        inis[name] = parser
    if not parser.has_section(section):
        return True, False
    if not any(parser.get(section, key, fallback="").strip() for key in _COVERAGE_SCOPE_KEYS):
        warn_once(
            warnings,
            f"Preserved bare --cov for {name} [{section}]. Configure source, source_pkgs, "
            "source_dirs, or include so subprocess tests do not record temporary files.",
        )
    return True, True


def _has_ini_coverage_scope(
    project: Project,
    inis: dict[str, configparser.ConfigParser],
    warnings: list[str] | None,
) -> tuple[bool, bool]:
    for name, section in _COVERAGE_INI_SECTIONS:
        ok, found = _ini_section_scope(project, inis, name, section, warnings)
        if not ok or found:
            return ok, found
    return True, False


def coverage_mode(project: Project, warnings: list[str] | None = None) -> CoverageMode:
    manifest = project.manifests["python"]
    ok_opts, tokens, inis = _active_addopts(project, manifest, warnings)
    if not ok_opts:
        return "bare"
    scan = _AddoptsScan()
    _scan_addopts(tokens, scan)
    if scan.scoped:
        return "omit"
    ok_cov, has_cov = _has_coverage_run_scope(manifest, warnings)
    if not ok_cov or has_cov:
        return "bare"
    ok_ext, has_ext = _has_ini_coverage_scope(project, inis, warnings)
    if not ok_ext or has_ext:
        return "bare"
    if scan.cov_config:
        warn_once(
            warnings,
            "Preserved bare --cov for pytest addopts --cov-config. Ensure that coverage "
            "config scopes source so subprocess tests do not record temporary files.",
        )
        return "bare"
    if scan.bare_cov:
        warn_once(
            warnings,
            "Pytest addopts sets unscoped --cov. Scope --cov=<root> in addopts or configure "
            "[tool.coverage.run] so subprocess tests do not record temporary files.",
        )
    return "scoped"
