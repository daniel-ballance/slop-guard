"""Raise and lower sampled production numbers by one and require the project's CI to notice."""

import ast
import hashlib
import os
import queue
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.inventory import file_at
from slop_guard.adoption.local import CheckError, FailureKind
from slop_guard.discovery import norm_rel

KEY = "equivalent"
FIELDS = {"source", "fragment", "reason"}
ONE_WAY = "to"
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
    new: tuple[str, ...]


def _written(value: float, text: str) -> str:
    return f"({text})" if value < 0 else text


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
        old = text[start:end]
        new = tuple(_written(v, repr(v)) for v in (value + 1, value - 1) if v != value)
        if _same(old, value) and new:
            rows.append(Constant(source, start, end, old, new))
    return rows


def _same(old: str, value: float) -> bool:
    try:
        return ast.literal_eval(old) == value
    except (SyntaxError, ValueError):
        return False


def _moved(old: str, step: int) -> str | None:
    body = old.removesuffix("n").replace("_", "")
    tail = old[len(old.removesuffix("n")) :]
    try:
        if body[:2].lower() == "0x":
            value = int(body, 16) + step
            return _written(value, str(value) + tail)
        if body.isdecimal():
            value = int(body) + step
            legacy = len(body) > 1 and body.startswith("0")
            return None if legacy else _written(value, str(value) + tail)
        moved = float(body) + step
        return None if tail or moved == float(body) else _written(moved, repr(moved))
    except ValueError:
        return None


def _typescript(source: str, text: str) -> list[Constant]:
    plain = MASK.sub(lambda match: " " * len(match[0]), text)
    rows = []
    for match in NUMBER.finditer(plain):
        new = tuple(text for step in (1, -1) if (text := _moved(match[0], step)) is not None)
        if new:
            rows.append(Constant(source, match.start(), match.end(), match[0], new))
    return rows


def found(source: str, text: str) -> list[Constant]:
    rows = _python(source, text) if source.endswith(".py") else _typescript(source, text)
    return sorted(rows, key=lambda row: row.start)


def validate(case: dict, engine: str) -> None:
    entries = case.get(KEY, [])
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict)
        and FIELDS <= entry.keys() <= FIELDS | {ONE_WAY}
        and all(isinstance(value, str) and value.strip() for value in entry.values())
        and "\n" not in entry["fragment"]
        and len(entry["reason"].split()) >= MIN_REASON
        for entry in entries
    ):
        msg = (
            f"Use [[{engine}.ci.{KEY}]] in {MANIFEST} with source, a one-line fragment that "
            f"contains exactly one number, a reason of a few words and optional {ONE_WAY} "
            'naming the one changed value that makes no difference, such as to = "-1".'
        )
        raise ValueError(msg)
    for entry in entries:
        norm_rel(entry["source"])


Change = tuple[Constant, str]


@dataclass(frozen=True)
class Selection:
    texts: dict[str, str]
    total: int
    waived: int
    chosen: list[Constant]
    changes: list[Change]


def _waived(rows: list[Constant], texts: dict[str, str], entries: list[dict]) -> set[Change]:
    waived: set[Change] = set()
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
        row = inside[0]
        named = [new for new in row.new if entry.get(ONE_WAY, new).strip("()") == new.strip("()")]
        if not named:
            msg = (
                f"Stale equivalent constant in {MANIFEST}. {ONE_WAY} = {entry[ONE_WAY]!r} is "
                f"not a change Slop Guard makes to {row.old} in {source}. Use one of "
                f"{', '.join(row.new)} or omit {ONE_WAY}."
            )
            raise CheckError(FailureKind.STALE_PROBE, msg)
        waived.update((row, new) for new in named)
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


def describe(row: Constant, text: str) -> tuple[int, str]:
    line = text.count("\n", 0, row.start) + 1
    begin = text.rfind("\n", 0, row.start) + 1
    stop = text.find("\n", row.end)
    stop = stop if stop >= 0 else len(text)
    if stop - begin > MAX_LINE:
        begin, stop = max(begin, row.start - CONTEXT), min(stop, row.end + CONTEXT)
    excerpt = f"{text[begin : row.start]}[{row.old}]{text[row.end : stop]}".strip()
    return line, excerpt


def _place(row: Constant, new: str, text: str) -> str:
    line, excerpt = describe(row, text)
    return f"{row.source}:{line} {row.old} to {new} at {excerpt!r}"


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


def _write(root: Path, clock: dict[str, int], name: str, content: str) -> None:
    clock[name] += 1
    path = file_at(root, name)
    path.write_text(content, encoding="utf-8")
    os.utime(path, (clock[name], clock[name]))


def _attempts(
    roots: list[Path],
    texts: dict[str, str],
    changes: list[tuple[Constant, str]],
    rejects: Callable[[Path], bool],
) -> list[bool | None]:
    """Try each change in whichever copy is free, keeping results in change order."""
    clocks = {
        root: {name: int(file_at(root, name).stat().st_mtime) for name in texts} for root in roots
    }
    free: queue.SimpleQueue[Path] = queue.SimpleQueue()
    for root in roots:
        free.put(root)
    outcomes: list[bool | None] = [None] * len(changes)
    lock = threading.Lock()
    start = time.monotonic()

    def attempt(index: int) -> None:
        with lock:
            if any(o is not None for o in outcomes) and time.monotonic() - start > BUDGET:
                return
            outcomes[index] = True
        row, new = changes[index]
        text = texts[row.source]
        root = free.get()
        try:
            _write(root, clocks[root], row.source, text[: row.start] + new + text[row.end :])
            try:
                outcomes[index] = rejects(root)
            finally:
                _write(root, clocks[root], row.source, text)
        finally:
            free.put(root)

    with ThreadPoolExecutor(max_workers=len(roots)) as executor:
        list(executor.map(attempt, range(len(changes))))
    return outcomes


def select(root: Path, names: Iterable[str], case: dict) -> Selection:
    rows, texts = collect(root, names)
    waived = _waived(rows, texts, case.get(KEY, []))
    chosen = sample([row for row in rows if any((row, new) not in waived for new in row.new)])
    changes = [(row, new) for row in chosen for new in row.new if (row, new) not in waived]
    return Selection(texts, len(rows), len(waived), chosen, changes)


def run(
    roots: list[Path],
    engine: str,
    names: Iterable[str],
    case: dict,
    rejects: Callable[[Path], bool],
) -> str:
    selection = select(roots[0], names, case)
    outcomes = _attempts(roots, selection.texts, selection.changes, rejects)
    tried = sum(o is not None for o in outcomes)
    survivors = [
        change for change, kept in zip(selection.changes, outcomes, strict=True) if kept is False
    ]
    summary = (
        f"Constant trial. CI rejected {tried - len(survivors)} of {tried} single changes, "
        f"up and down by one, to {len(selection.chosen)} numbers sampled from {selection.total}. "
        f"{selection.waived} changes declared equivalent.\n"
    )
    sys.stdout.write(summary)
    if survivors:
        places = "; ".join(
            _place(*pair, selection.texts[pair[0].source]) for pair in survivors[:MAX_REPORTED]
        )
        msg = (
            f"Clean CI accepted changed constants. {case['argv']!r} still passed after "
            f"{len(survivors)} of {tried} single changes: {places}. Add a test that fails "
            "for each changed value. Only when a change cannot alter any result, list it "
            f"under [[{engine}.ci.{KEY}]] in {MANIFEST} with source, a one-line fragment "
            f"that contains only that number, reason and {ONE_WAY} set to the changed value. "
            f"Omit {ONE_WAY} only when neither direction can matter."
        )
        raise CheckError(FailureKind.MISSED_DEFECT, msg)
    return summary if tried == len(selection.changes) else ""
