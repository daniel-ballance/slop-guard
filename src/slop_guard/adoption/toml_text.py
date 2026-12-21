"""Low-level stdlib-only TOML scanning, formatting, and deep equality helpers."""

import json
import math
import re
import tomllib

_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_TRIPLE_D = '"""'
_TRIPLE_S = "'''"


def deep_equal(left: object, right: object) -> bool:
    """Type-sensitive deep equality for parsed TOML structures."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(deep_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            deep_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return left == right


def require_equal(actual: object, expected: object, label: str) -> None:
    """Raise ValueError when parsed TOML fails deep type-sensitive equality."""
    if not deep_equal(actual, expected):
        msg = f"Round-trip verification failed while {label}."
        raise ValueError(msg)


def _skip_multiline(line: str, index: int, quote: str) -> tuple[int, str | None]:
    ch = quote[0]
    length = len(line)
    while index < length:
        if quote == _TRIPLE_D and line[index] == "\\":
            index += 2
            continue
        if line.startswith(quote, index):
            end = index + 3
            while end < length and end < index + 5 and line[end] == ch:
                end += 1
            return end, None
        index += 1
    return length, quote


def _skip_single(line: str, index: int, ch: str) -> int:
    index += 1
    while index < len(line) and line[index] != ch:
        index += 2 if ch == '"' and line[index] == "\\" else 1
    return min(index + 1, len(line))


def _advance_state(line: str, quote: str | None, depth: int) -> tuple[str | None, int]:
    index = 0
    length = len(line)
    while index < length:
        if quote is not None:
            index, quote = _skip_multiline(line, index, quote)
            continue
        ch = line[index]
        if ch == "#":
            break
        if line.startswith((_TRIPLE_D, _TRIPLE_S), index):
            quote = line[index : index + 3]
            index += 3
        elif ch in {'"', "'"}:
            index = _skip_single(line, index, ch)
        elif ch in "[{":
            depth += 1
            index += 1
        elif ch in "]}":
            depth = max(0, depth - 1)
            index += 1
        else:
            index += 1
    return quote, depth


def _header_path(line: str) -> tuple[str, ...] | None:
    if not line.strip().startswith("["):
        return None
    try:
        parsed = tomllib.loads(line)
    except tomllib.TOMLDecodeError:
        return None
    path: list[str] = []
    node: object = parsed
    while isinstance(node, dict) and len(node) == 1:
        key, node = next(iter(node.items()))
        path.append(key)
        if isinstance(node, list) and len(node) == 1 and isinstance(node[0], dict):
            node = node[0]
    return tuple(path) if path and node == {} else None


def scan_sections(raw: str) -> list[tuple[tuple[str, ...], list[str]]]:
    """Split raw TOML text into (header_path, lines) sections respecting multiline values."""
    sections: list[tuple[tuple[str, ...], list[str]]] = [((), [])]
    quote: str | None = None
    depth = 0
    for line in raw.splitlines(keepends=True):
        if quote is None and depth == 0 and (header := _header_path(line)) is not None:
            sections.append((header, [line]))
        else:
            sections[-1][1].append(line)
            quote, depth = _advance_state(line, quote, depth)
    return sections


def format_key(key: str) -> str:
    """Format a TOML key, quoting when not a bare key."""
    return key if _BARE_KEY_RE.fullmatch(key) else json.dumps(key, ensure_ascii=False)


def format_value(value: object) -> str:
    """Format a supported TOML scalar or array value."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            msg = f"Unsupported non-finite float value {value!r}"
            raise ValueError(msg)
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(format_value(item) for item in value) + "]"
    msg = f"Unsupported TOML value type {type(value).__name__}"
    raise TypeError(msg)


def append_section(existing: str, section: str) -> str:
    """Append a rendered TOML section while preserving existing bytes verbatim."""
    if not existing:
        return section
    if existing.endswith(("\n\n", "\r\n\r\n")):
        return existing + section
    if existing.endswith("\n"):
        return existing + "\n" + section
    return existing + "\n\n" + section


def _line_ending(line: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    return "\n" if line.endswith("\n") else ""


def _statement_end(body: list[str], start: int) -> int:
    quote, depth = _advance_state(body[start], None, 0)
    end = start + 1
    while end < len(body) and (quote is not None or depth > 0):
        quote, depth = _advance_state(body[end], quote, depth)
        end += 1
    return end


def _replace_in_body(
    body: list[str], key_re: re.Pattern[str], replacement: str | None
) -> tuple[list[str], bool]:
    out: list[str] = []
    quote: str | None = None
    depth = 0
    index = 0
    matched = False
    while index < len(body):
        line = body[index]
        if quote is None and depth == 0 and not matched and key_re.match(line):
            end = _statement_end(body, index)
            if replacement is not None:
                out.append(replacement + _line_ending(body[end - 1]))
            matched = True
            index = end
            continue
        out.append(line)
        quote, depth = _advance_state(line, quote, depth)
        index += 1
    return out, matched


def replace_section_assignment(
    raw: str, target: tuple[str, ...], key_re: re.Pattern[str], replacement: str | None
) -> str | None:
    """Replace or remove one assignment inside target TOML section header."""
    out: list[str] = []
    matched = False
    for header, lines in scan_sections(raw):
        if header == target and not matched:
            updated_body, matched = _replace_in_body(lines[1:], key_re, replacement)
            out.extend([lines[0], *updated_body])
        else:
            out.extend(lines)
    return "".join(out) if matched else None
