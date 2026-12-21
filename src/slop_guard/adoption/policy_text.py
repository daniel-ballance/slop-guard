"""Safe stdlib-only TOML section relocation and rendering for Python policy migration."""

import re
import tomllib
from collections.abc import Mapping
from pathlib import Path

from slop_guard.adoption.inventory import file_at
from slop_guard.adoption.toml_text import (
    _header_path,
    append_section,
    deep_equal,
    format_key,
    format_value,
    replace_section_assignment,
    require_equal,
    scan_sections,
)

__all__ = [
    "_header_path",
    "append_section",
    "deep_equal",
    "format_key",
    "format_value",
    "read_raw",
    "remove_legacy_python_sections",
    "render_python_policy",
    "render_verification_section",
    "replace_python_verification",
    "require_equal",
    "scan_sections",
    "update_python_disabled_rules",
]

_LEGACY_KEYS = frozenset({"slop-guard", "slop-guard-verification"})
_DISABLED_RULES_RE = re.compile(
    r"""^[ \t]*(?:disabled_rules|"disabled_rules"|'disabled_rules')[ \t]*="""
)


def read_raw(root: Path, name: str) -> str:
    """Read raw UTF-8 bytes preserving exact line endings and refusing symlinks."""
    path = file_at(root, name)
    if path.exists() and not path.is_file():
        msg = f"Expected a regular file at {name!r}"
        raise ValueError(msg)
    return path.read_bytes().decode("utf-8") if path.is_file() else ""


def _trailing_comments(lines: list[str]) -> list[str]:
    body = lines[1:]
    idx = len(body)
    while idx > 0 and (body[idx - 1].strip() == "" or body[idx - 1].lstrip().startswith("#")):
        idx -= 1
    tail = body[idx:]
    for pos, line in enumerate(tail):
        if line.lstrip().startswith("#"):
            return tail[pos:]
    return []


def _remove_sections(
    sections: list[tuple[tuple[str, ...], list[str]]],
    owned_headers: set[tuple[str, ...]],
) -> str:
    kept: list[str] = []
    last_owned = False
    for index, (header, lines) in enumerate(sections):
        if header in owned_headers:
            last_owned = True
            if any(h not in owned_headers for h, _ in sections[index + 1 :]):
                kept.extend(_trailing_comments(lines))
        else:
            last_owned = False
            kept.extend(lines)
    if last_owned:
        while kept and kept[-1].strip() == "":
            kept.pop()
    return "".join(kept)


def _collect_legacy_owned(
    sections: list[tuple[tuple[str, ...], list[str]]],
) -> set[tuple[str, ...]]:
    owned: set[tuple[str, ...]] = set()
    for header, lines in sections:
        if header[:1] == ("tool",) and header[1:2] and header[1] in _LEGACY_KEYS:
            owned.add(header)
            if header == ("tool", "slop-guard"):
                part = tomllib.loads("".join(lines))
                if "verification" in part.get("tool", {}).get("slop-guard", {}):
                    msg = (
                        "Inline or dotted verification under [tool.slop-guard] is unsupported; "
                        "use [tool.slop-guard-verification]."
                    )
                    raise ValueError(msg)
    return owned


def remove_legacy_python_sections(raw: str) -> str:
    """Remove [tool.slop-guard*] sections from pyproject.toml while preserving all else."""
    original = tomllib.loads(raw)
    sections = scan_sections(raw)
    owned = _collect_legacy_owned(sections)
    updated = _remove_sections(sections, owned)
    remaining = tomllib.loads(updated)
    rem_tool = remaining.get("tool")
    if isinstance(rem_tool, dict) and (_LEGACY_KEYS & rem_tool.keys()):
        msg = "Unsupported inline table or dotted key for tool.slop-guard in pyproject.toml."
        raise ValueError(msg)
    expected = dict(original)
    orig_tool = {k: v for k, v in dict(original.get("tool", {})).items() if k not in _LEGACY_KEYS}
    if orig_tool or any(header == ("tool",) for header, _ in sections):
        expected["tool"] = orig_tool
    else:
        expected.pop("tool", None)
    require_equal(remaining, expected, "editing pyproject.toml")
    return updated


def _format_inline_table(mapping: dict[str, object]) -> str:
    if not mapping:
        return "{}"
    entries = ", ".join(f"{format_key(k)} = {format_value(v)}" for k, v in mapping.items())
    return "{ " + entries + " }"


def _render_profiles(profiles: object, lines: list[str]) -> None:
    if not isinstance(profiles, dict):
        return
    for name, raw_profile in profiles.items():
        if not isinstance(raw_profile, dict):
            msg = f"Expected table for verification profile {name!r}"
            raise TypeError(msg)
        lines.extend(["", f"[python-verification.profiles.{format_key(name)}]"])
        for p_key, p_val in raw_profile.items():
            lines.append(f"{format_key(p_key)} = {format_value(p_val)}")


def _render_areas(areas: object, lines: list[str]) -> None:
    if not isinstance(areas, list):
        return
    for area in areas:
        if not isinstance(area, dict):
            msg = "Expected table for verification area entry"
            raise TypeError(msg)
        lines.extend(["", "[[python-verification.areas]]"])
        for a_key, a_val in area.items():
            if a_key in {"regressions", "profile_checks"} and isinstance(a_val, dict):
                lines.append(f"{format_key(a_key)} = {_format_inline_table(a_val)}")
            else:
                lines.append(f"{format_key(a_key)} = {format_value(a_val)}")


def render_verification_section(verification: Mapping[str, object]) -> str:
    """Render [python-verification], profiles, and areas in original order."""
    lines = ["[python-verification]"]
    for key, value in verification.items():
        if key == "profiles" and isinstance(value, dict):
            if not value:
                lines.append("profiles = {}")
            continue
        if key == "areas" and isinstance(value, list):
            if not value:
                lines.append("areas = []")
            continue
        lines.append(f"{format_key(key)} = {format_value(value)}")
    _render_profiles(verification.get("profiles"), lines)
    _render_areas(verification.get("areas"), lines)
    return "\n".join(lines) + "\n"


def render_python_policy(
    policy: Mapping[str, object], verification: Mapping[str, object] | None
) -> str:
    """Render [python] and optional [python-verification] sections."""
    lines = ["[python]"]
    for key, value in policy.items():
        if key == "verification":
            continue
        lines.append(f"{format_key(key)} = {format_value(value)}")
    rendered = "\n".join(lines) + "\n"
    if verification is not None:
        rendered += "\n" + render_verification_section(verification)
    return rendered


def update_python_disabled_rules(raw: str, kept: list[str]) -> str:
    """Update or remove [python].disabled_rules in slop-guard.toml with round-trip check."""
    original = tomllib.loads(raw)
    replacement = f"disabled_rules = {format_value(kept)}" if kept else None
    updated = replace_section_assignment(raw, ("python",), _DISABLED_RULES_RE, replacement)
    if updated is None:
        msg = "Cannot safely update [python].disabled_rules in slop-guard.toml."
        raise ValueError(msg)
    expected = dict(original)
    py_table = dict(original["python"])
    if kept:
        py_table["disabled_rules"] = kept
    else:
        py_table.pop("disabled_rules", None)
    expected["python"] = py_table
    require_equal(tomllib.loads(updated), expected, "updating slop-guard.toml")
    return updated


def replace_python_verification(raw: str, verification: Mapping[str, object]) -> str:
    """Replace or append [python-verification] in slop-guard.toml with round-trip check."""
    original = tomllib.loads(raw)
    sections = scan_sections(raw)
    owned: set[tuple[str, ...]] = set()
    for header, lines in sections:
        if header and (
            header[0] == "python-verification" or header[:2] == ("python", "verification")
        ):
            owned.add(header)
        elif header == ("python",):
            part = tomllib.loads("".join(lines))
            if "verification" in part.get("python", {}):
                msg = (
                    "Inline or dotted verification under [python] is unsupported; "
                    "use [python-verification]."
                )
                raise ValueError(msg)
    stripped = _remove_sections(sections, owned)
    updated = append_section(stripped, render_verification_section(verification))
    expected = dict(original)
    py_table = dict(original["python"])
    py_table.pop("verification", None)
    expected["python"] = py_table
    expected["python-verification"] = verification
    require_equal(tomllib.loads(updated), expected, "updating slop-guard.toml")
    return updated
