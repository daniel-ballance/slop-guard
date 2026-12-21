"""Change sampled production numbers one at a time and require the project's CI to notice."""

import ast
import hashlib
import os
import re
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.inventory import file_at
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.discovery import norm_rel

KEY = "equivalent"
FIELDS = {"source", "fragment", "reason"}
SUFFIXES = {".py", ".ts", ".mts", ".cts"}
SAMPLES = 12
BUDGET = 120
MAX_SOURCE = 400_000
MAX_REPORTED = 8
MIN_REASON = 3
CONTEXT = 40
MAX_LINE = 120
MASK = re.compile(
    r"""//[^\n]*|/\*.*?\*/|'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`""",
    re.DOTALL,
)
NUMBER = re.compile(
    r"(?<![\w$.])(?:0[xX][\da-fA-F_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)n?(?![\w$.])"
)


@dataclass(frozen=True)
class Constant:
    source: str
    start: int
    end: int
    old: str
    new: str


def _python(source: str, text: str) -> list[Constant]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    lines = text.split("\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)

    def at(line: int, column: int) -> int:
        prefix = lines[line - 1].encode()[:column].decode(errors="ignore")
        return starts[line - 1] + len(prefix)

    rows = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant):
            continue
        value = node.value
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        if node.end_lineno is None or node.end_col_offset is None:
            continue
        start, end = at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset)
        old, new = text[start:end], repr(value + 1)
        if _same(old, value) and new != repr(value):
            rows.append(Constant(source, start, end, old, new))
    return rows


def _same(old: str, value: float) -> bool:
    try:
        return ast.literal_eval(old) == value
    except (SyntaxError, ValueError):
        return False


def _bump(old: str) -> str | None:
    body = old.removesuffix("n").replace("_", "")
    try:
        if body[:2].lower() == "0x":
            return str(int(body, 16) + 1) + old[len(old.removesuffix("n")) :]
        if body.isdecimal():
            legacy = len(body) > 1 and body.startswith("0")
            return None if legacy else str(int(body) + 1) + old[len(old.removesuffix("n")) :]
        return None if old.endswith("n") else repr(float(body) + 1)
    except ValueError:
        return None


def _typescript(source: str, text: str) -> list[Constant]:
    plain = MASK.sub(lambda match: " " * len(match[0]), text)
    rows = []
    for match in NUMBER.finditer(plain):
        new = _bump(match[0])
        if new is not None:
            rows.append(Constant(source, match.start(), match.end(), match[0], new))
    return rows


def found(source: str, text: str) -> list[Constant]:
    rows = _python(source, text) if source.endswith(".py") else _typescript(source, text)
    return sorted(rows, key=lambda row: row.start)


def validate(case: dict, engine: str) -> None:
    entries = case.get(KEY, [])
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict)
        and entry.keys() == FIELDS
        and all(isinstance(value, str) and value.strip() for value in entry.values())
        and "\n" not in entry["fragment"]
        and len(entry["reason"].split()) >= MIN_REASON
        for entry in entries
    ):
        msg = (
            f"Use [[{engine}.ci.{KEY}]] in {MANIFEST} with source, a one-line fragment that "
            "contains exactly one number, and a reason of a few words."
        )
        raise ValueError(msg)
    for entry in entries:
        norm_rel(entry["source"])


def _waived(rows: list[Constant], texts: dict[str, str], entries: list[dict]) -> set[Constant]:
    waived = set()
    for entry in entries:
        source, fragment = norm_rel(entry["source"]), entry["fragment"]
        text = texts.get(source, "")
        start = text.find(fragment)
        inside = [
            row
            for row in rows
            if row.source == source and start <= row.start and row.end <= start + len(fragment)
        ]
        if text.count(fragment) != 1 or len(inside) != 1:
            msg = (
                f"Stale equivalent constant in {MANIFEST}. Expected {fragment!r} once in "
                f"{source} with exactly one number inside. Found {text.count(fragment)} "
                f"matches and {len(inside)} numbers. Refresh or remove the entry."
            )
            raise CheckError(FailureKind.STALE_PROBE, msg)
        waived.add(inside[0])
    return waived


def _rank(row: Constant, order: int) -> str:
    return hashlib.sha256(f"{row.source}\0{row.old}\0{order}".encode()).hexdigest()


def sample(rows: list[Constant]) -> list[Constant]:
    seen: dict[tuple[str, str], int] = {}
    ranked = []
    for row in rows:
        order = seen.get((row.source, row.old), 0)
        seen[row.source, row.old] = order + 1
        ranked.append((_rank(row, order), row))
    return [row for _, row in sorted(ranked, key=lambda item: item[0])[:SAMPLES]]


def _place(row: Constant, text: str) -> str:
    line = text.count("\n", 0, row.start) + 1
    begin = text.rfind("\n", 0, row.start) + 1
    stop = text.find("\n", row.end)
    stop = stop if stop >= 0 else len(text)
    if stop - begin > MAX_LINE:
        begin, stop = max(begin, row.start - CONTEXT), min(stop, row.end + CONTEXT)
    excerpt = f"{text[begin : row.start]}[{row.old}]{text[row.end : stop]}".strip()
    return f"{row.source}:{line} {row.old} to {row.new} at {excerpt!r}"


def collect(root: Path, names: Iterable[str]) -> tuple[list[Constant], dict[str, str]]:
    rows: list[Constant] = []
    texts = {}
    for name in sorted(names):
        path = file_at(root, name)
        if (
            PurePosixPath(name).suffix not in SUFFIXES
            or not path.is_file()
            or path.stat().st_size > MAX_SOURCE
        ):
            continue
        try:
            texts[name] = path.read_text(encoding="utf-8")
        except ValueError:
            continue
        rows.extend(found(name, texts[name]))
    return rows, texts


def run(
    root: Path, engine: str, names: Iterable[str], case: dict, rejects: Callable[[], bool]
) -> None:
    rows, texts = collect(root, names)
    waived = _waived(rows, texts, case.get(KEY, []))
    chosen = sample([row for row in rows if row not in waived])
    survivors = []
    clock = {name: int(file_at(root, name).stat().st_mtime) for name in texts}
    start = time.monotonic()
    tried = 0

    def write(name: str, content: str) -> None:
        clock[name] += 1
        path = file_at(root, name)
        path.write_text(content, encoding="utf-8")
        os.utime(path, (clock[name], clock[name]))

    for row in chosen:
        if tried and time.monotonic() - start > BUDGET:
            break
        tried += 1
        text = texts[row.source]
        write(row.source, text[: row.start] + row.new + text[row.end :])
        try:
            if not rejects():
                survivors.append(row)
        finally:
            write(row.source, text)
    sys.stdout.write(
        f"Constant trial. CI rejected {tried - len(survivors)} of {tried} single changes "
        f"sampled from {len(rows)} numbers. {len(waived)} declared equivalent.\n"
    )
    if survivors:
        places = "; ".join(_place(row, texts[row.source]) for row in survivors[:MAX_REPORTED])
        msg = (
            f"Clean CI accepted changed constants. {case['argv']!r} still passed after "
            f"{len(survivors)} of {tried} single changes: {places}. Add a test that fails "
            "for each changed value. Only when no behaviour depends on a number, list it "
            f"under [[{engine}.ci.{KEY}]] in {MANIFEST} with source, a one-line fragment "
            "that contains only that number, and reason."
        )
        raise CheckError(FailureKind.MISSED_DEFECT, msg)
