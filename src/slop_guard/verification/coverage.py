"""Validate changed LCOV lines and decisions independently of aggregate scores."""

import ast
import re
from pathlib import Path


def _number(raw: str) -> int:
    if not re.fullmatch(r"[0-9]+", raw):
        msg = f"Invalid LCOV count {raw!r}"
        raise ValueError(msg)
    return int(raw)


def _record(lines: list[str]) -> tuple[dict[int, int], dict[tuple[int, str, str], int]]:
    hits: dict[int, int] = {}
    decisions: dict[tuple[int, str, str], int] = {}
    for line in lines:
        if line.startswith("DA:"):
            number, count, *_ = line[3:].split(",")
            n = _number(number)
            if n == 0 or n in hits:
                msg = f"Invalid or repeated DA record {line}"
                raise ValueError(msg)
            hits[n] = _number(count)
        elif line.startswith("BRDA:"):
            number, block, branch, taken = line[5:].split(",")
            key = (_number(number), block, branch)
            if not block or not branch or key in decisions:
                msg = f"Invalid or repeated BRDA record {line}"
                raise ValueError(msg)
            decisions[key] = 0 if taken == "-" else _number(taken)
    return hits, decisions


def _files(root: Path, report: str) -> dict[str, list[str]]:
    files: dict[str, list[str]] = {}
    current = ""
    for line in report.splitlines():
        if line.startswith("SF:"):
            name = (root / line[3:]).resolve().relative_to(root).as_posix()
            if current or name in files or not (root / name).is_file():
                msg = f"Invalid or duplicate LCOV source {name}"
                raise ValueError(msg)
            current = name
            files[name] = []
        elif line == "end_of_record":
            if not current:
                msg = "Unexpected LCOV terminator"
                raise ValueError(msg)
            current = ""
        elif current:
            files[current].append(line)
    if current:
        msg = "Truncated LCOV record"
        raise ValueError(msg)
    return files


def _statements(path: Path, added: set[int], hits: dict[int, int]) -> tuple[list[int], set[int]]:
    executable = (
        ast.Assign,
        ast.AugAssign,
        ast.Return,
        ast.Raise,
        ast.If,
        ast.For,
        ast.While,
        ast.Assert,
        ast.With,
        ast.AsyncWith,
        ast.AsyncFor,
        ast.Import,
        ast.ImportFrom,
    )
    missing: set[int] = set()
    mapped: set[int] = set()
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, executable) and node.lineno in added and node.lineno not in hits:
            missing.add(node.lineno)
        if isinstance(
            node, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return, ast.Raise, ast.Assert)
        ):
            if node.lineno not in hits or node.lineno in added:
                continue
            span = range(node.lineno + 1, (node.end_lineno or node.lineno) + 1)
            if any(line in added and line not in hits for line in span):
                mapped.add(node.lineno)
    return sorted(missing), mapped


def _sample(
    root: Path, files: dict[str, list[str]], sources: set[str], *, branches: bool
) -> dict[str, list[list[int]]]:
    for name in sorted(sources.intersection(files)):
        hits, decisions = _record(files[name])
        if branches and not decisions:
            continue
        lines = (root / name).read_bytes().splitlines()
        for n, count in hits.items():
            if count and n <= len(lines) and lines[n - 1].strip():
                return {name: [[n, n]]}
    msg = (
        "First-edit coverage needs a positive LCOV counter on a production line. "
        "Emit relative SF paths, DA counts and any required BRDA data even on a clean diff."
    )
    raise ValueError(msg)


def check_coverage(
    root: Path,
    report: str,
    changed: dict[str, list[list[int]]],
    *,
    branches: bool,
    sample: set[str] | None = None,
) -> tuple[list[str], dict[str, object]]:
    files = _files(root, report)
    if sample is not None and sample and not changed:
        changed = _sample(root, files, sample, branches=branches)
    errors = []
    summary = {}
    for name, ranges in changed.items():
        hits, decisions = _record(files.get(name, []))
        added = {n for start, end in ranges for n in range(start, end + 1)}
        unmeasured, mapped = _statements(root / name, added, hits)
        observed = sorted((hits.keys() & added) | mapped)
        missed = [n for n in observed if hits[n] == 0]
        uncovered = sorted(
            {
                n
                for (n, _, _), count in decisions.items()
                if (n in added or n in mapped) and not count
            }
        )
        summary[name] = {
            "measured": observed,
            "statement_lines": sorted(mapped),
            "missed": missed,
            "missed_branches": uncovered,
            "unmeasured": unmeasured,
        }
        if observed and unmeasured:
            errors.append(f"{name} has no LCOV counters for changed statements on {unmeasured}")
        if not observed:
            errors.append(f"{name} has no LCOV data for changed lines. Instrument this source.")
        if missed:
            errors.append(f"{name} lines {missed} have zero executions. Add a focused test.")
        if branches and not decisions:
            errors.append(f"{name} has no branch data. Enable branch instrumentation.")
        if branches and uncovered:
            errors.append(f"{name} lines {uncovered} have untested decisions.")
    return errors, summary
