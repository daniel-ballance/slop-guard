"""Cross-version root pytest config parsing and strict addopts validation."""

from __future__ import annotations

import shlex
import tomllib
from pathlib import Path, PurePosixPath

from slop_guard.config import SlopGuardConfig

PYTEST_CONFIGS: tuple[str, ...] = (
    "pytest.toml",
    ".pytest.toml",
    "pytest.ini",
    ".pytest.ini",
    "pyproject.toml",
    "tox.ini",
    "setup.cfg",
)
_TOML_ONLY_CONFIGS = frozenset({"pytest.toml", ".pytest.toml"})
_ALWAYS_SELECT = frozenset({"pytest.ini", ".pytest.ini"})
_DANGEROUS_PREFIXES = (
    "-o",
    "--override",
    "-c",
    "--config-file",
    "--rootdir",
    "--confcutdir",
    "--pyarg",
)
_SAFE_SHORT_VALUE_FLAGS = frozenset({"-k", "-m", "-W", "-n", "-r"})
_SAFE_LONG_VALUE_FLAGS = frozenset(
    {
        "--tb",
        "--maxfail",
        "--timeout",
        "--timeout-method",
        "--color",
        "--durations",
        "--durations-min",
        "--log-level",
        "--log-cli-level",
        "--capture",
        "--show-capture",
        "--assert",
        "--import-mode",
        "--cov-report",
        "--cov-fail-under",
        "--junitxml",
        "--randomly-seed",
    }
)
_TOML_ERRORS = (OSError, UnicodeError, tomllib.TOMLDecodeError, RecursionError)
_INI_ERRORS = (OSError, UnicodeError, ValueError)
_COMMENT_CHARS = ("#", ";")


def _split_ini_pair(text: str) -> tuple[str, str]:
    if "=" in text and ":" not in text.split("=", 1)[0]:
        name, value = text.split("=", 1)
    elif ":" in text:
        name, value = text.split(":", 1)
    else:
        raise ValueError
    return name.strip(), value.strip()


def _parse_ini_line(line: str) -> tuple[str | None, str | None]:
    stripped = line.lstrip()
    if not stripped or stripped[0] in _COMMENT_CHARS:
        return None, None
    text = line.rstrip()
    if text[0] == "[":
        header = text.split("#", 1)[0].split(";", 1)[0].rstrip()
        if header.endswith("]"):
            return header[1:-1], None
        return None, text.strip()
    if not text[0].isspace():
        return _split_ini_pair(text)
    return None, text.strip()


def _apply_ini_entry(
    sections: dict[str, dict[str, str]],
    section: str | None,
    name: str,
    data: str | None,
) -> tuple[str, str | None, list[str] | None]:
    if data is None:
        if not name or name in sections:
            raise ValueError
        sections[name] = {}
        return name, None, None
    if section is None or name in sections[section]:
        raise ValueError
    values = [data] if data else []
    sections[section][name] = "\n".join(values)
    return section, name, values


def _parse_iniconfig(text: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    section: str | None = None
    values: list[str] | None = None
    key: str | None = None
    for raw_line in text.removeprefix("\ufeff").splitlines(keepends=True):
        name, data = _parse_ini_line(raw_line)
        if name is not None:
            section, key, values = _apply_ini_entry(sections, section, name, data)
        elif data is not None:
            if section is None or values is None or key is None:
                raise ValueError
            values.append(data)
            sections[section][key] = "\n".join(values)
    return sections


def _load_pyproject_section(path: Path) -> tuple[bool, dict[str, object] | None]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except _TOML_ERRORS:
        return True, None
    tool = data.get("tool")
    if tool is None or (isinstance(tool, dict) and "pytest" not in tool):
        return False, None
    pytest_cfg = tool.get("pytest") if isinstance(tool, dict) else None
    if not isinstance(pytest_cfg, dict):
        return True, None
    ini = pytest_cfg.get("ini_options")
    if len(pytest_cfg) == 1 and isinstance(ini, dict):
        return True, ini
    return True, None


def _load_ini_section(path: Path, name: str) -> tuple[bool, dict[str, object] | None]:
    try:
        sections = _parse_iniconfig(path.read_text(encoding="utf-8"))
    except _INI_ERRORS:
        return True, None
    section_name = "tool:pytest" if name == "setup.cfg" else "pytest"
    if section_name in sections:
        return True, dict(sections[section_name])
    if name == "setup.cfg" and "pytest" in sections:
        return True, None
    return name in _ALWAYS_SELECT, None


def find_active_pytest_section(root: Path, config: SlopGuardConfig) -> dict[str, object] | None:
    """Return the active cross-version root pytest config table, or None to fail closed."""
    for name in PYTEST_CONFIGS:
        path = root / name
        if path.is_symlink():
            return None
        if not path.is_file():
            continue
        if name in _TOML_ONLY_CONFIGS:
            return None
        if name == "pyproject.toml":
            selected, section = _load_pyproject_section(path)
        else:
            selected, section = _load_ini_section(path, name)
        if selected:
            return section if name in config.allowed_tool_configs else None
    return None


def parse_option_list(raw: object, *, required: bool = False) -> tuple[str, ...] | None:
    """Parse a pytest args-style option value from TOML list or INI string."""
    if raw is None:
        return None if required else ()
    if isinstance(raw, list):
        return tuple(raw) if all(isinstance(item, str) for item in raw) else None
    if isinstance(raw, str):
        try:
            return tuple(shlex.split(raw))
        except ValueError:
            return None
    return None


def _short_flag_is_unsafe(arg: str) -> bool:
    for ch in arg[1:]:
        if ch in "ocp":
            return True
        if ch in "kmWnr":
            return False
    return False


def _has_value_arg(addopts: tuple[str, ...], idx: int) -> bool:
    return idx + 1 < len(addopts) and not addopts[idx + 1].startswith("-")


def _advance_option(addopts: tuple[str, ...], idx: int) -> int | None:
    arg = addopts[idx]
    if arg.startswith("--"):
        if arg in _SAFE_LONG_VALUE_FLAGS:
            return idx + 2 if _has_value_arg(addopts, idx) else None
        return idx + 1
    if len(arg) == 1 or _short_flag_is_unsafe(arg):
        return None
    if arg in _SAFE_SHORT_VALUE_FLAGS:
        return idx + 2 if _has_value_arg(addopts, idx) else None
    return idx + 1


def _advance_addopts(addopts: tuple[str, ...], idx: int) -> int | None:
    arg = addopts[idx]
    if arg == "--":
        return None if idx + 1 < len(addopts) else len(addopts)
    if arg == "-p":
        return idx + 2 if idx + 1 < len(addopts) and addopts[idx + 1].startswith("no:") else None
    if arg.startswith("-p"):
        return idx + 1 if arg.startswith("-pno:") else None
    if arg.startswith(_DANGEROUS_PREFIXES):
        return None
    if arg.startswith("-"):
        return _advance_option(addopts, idx)
    return None


def has_unsafe_addopts(addopts: tuple[str, ...]) -> bool:
    """Return True when addopts may override config, load plugins, or pass collection targets."""
    idx = 0
    while idx < len(addopts):
        nxt = _advance_addopts(addopts, idx)
        if nxt is None:
            return True
        idx = nxt
    return False


def is_invalid_rel_path(entry: str) -> bool:
    """Return True when entry is empty, absolute, contains backslashes, NUL, or traversal."""
    return (
        not entry
        or entry.startswith("/")
        or "\\" in entry
        or "\x00" in entry
        or ".." in PurePosixPath(entry).parts
    )


def has_symlink_component(root: Path, rel_path: str) -> bool:
    """Return True when any prefix component of rel_path under root is a symlink."""
    current = root
    for segment in PurePosixPath(rel_path).parts:
        current = current / segment
        if current.is_symlink():
            return True
    return False
