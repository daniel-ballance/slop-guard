"""Estimate code under maintenance using the project's declared source and test areas."""

import ast
import os
from collections import Counter
from pathlib import Path
from typing import TypedDict

from slop_guard.adoption.inventory import Project, file_at
from slop_guard.git import GitTrustError, run_git_bytes

SOURCE = {"python": (".py", ".pyi"), "ts": (".ts", ".mts", ".cts", ".tsx", ".svelte")}
LIMIT = 2_000_000
WORK = ("tests", "verification", "configuration", "snapshots")


def _under(name: str, paths: tuple[str, ...]) -> bool:
    return any(root in (".", name) or name.startswith(root + "/") for root in paths)


def _kind(name: str, engine: str, policy: dict[str, object]) -> str:
    if name.startswith("verification/"):
        return (
            "configuration"
            if name.endswith((".toml", ".json", ".yml", ".yaml"))
            else "verification"
        )
    if name.endswith(".snap"):
        return "snapshots"
    if not name.endswith(SOURCE[engine]):
        return ""
    tests = policy.get("test_roots", ["tests", "test", "__tests__"])
    sources = policy.get("source_roots", ["src", "lib"])
    if isinstance(tests, list) and _under(name, tuple(tests)):
        return "tests"
    if engine == "ts" and (".test." in name or ".spec." in name or "/__tests__/" in name):
        return "tests"
    return "source" if isinstance(sources, list) and _under(name, tuple(sources)) else ""


def _git(root: Path, *args: str) -> list[bytes]:
    result = run_git_bytes(root, list(args))
    if result.returncode:
        msg = "Could not measure file changes."
        raise GitTrustError(msg)
    return result.stdout.split(b"\0")[:-1]


def _deltas(root: Path, base: str) -> dict[str, int]:
    rows = _git(
        root,
        "diff",
        "--relative",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--numstat",
        "-z",
        base,
        "--",
        ".",
    )
    changes = {}
    for row in rows:
        added, removed, name = row.split(b"\t", 2)
        if added.isdigit() and removed.isdigit():
            changes[os.fsdecode(name)] = int(added) - int(removed)
    return changes


def _statements(data: bytes) -> int | None:
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError):
        return None
    return sum(isinstance(node, ast.stmt) for node in ast.walk(tree))


def _files(project: Project, engine: str, base: str) -> dict[str, dict[str, int]]:
    root = project.root
    changes = _deltas(root, base)
    untracked = {
        os.fsdecode(p)
        for p in _git(root, "ls-files", "-oz", "--exclude-per-directory=.gitignore", "--", ".")
    }
    tracked = {os.fsdecode(p) for p in _git(root, "ls-files", "-cz", "--", ".")}
    rows = {}
    for name in sorted((project.files & (tracked | untracked)) | changes.keys()):
        kind = _kind(name, engine, project.policy.get(engine, {}))
        if not kind:
            continue
        path = file_at(root, name)
        if path.is_file() and path.stat().st_size > LIMIT:
            rows[name] = {"unmeasured_files": 1}
            continue
        data = path.read_bytes() if path.is_file() else b""
        if b"\0" in data:
            rows[name] = {"unmeasured_files": 1}
            continue
        total = data.count(b"\n") + int(bool(data) and not data.endswith(b"\n"))
        change = total if name in untracked else changes.get(name, 0)
        metrics = {kind: total, kind + "_delta": change}
        if kind == "tests" and engine == "python":
            statements = _statements(data)
            if statements is not None:
                metrics["test_statements"] = statements
        rows[name] = metrics
    return rows


def _sum(rows: dict[str, dict[str, int]], paths: tuple[str, ...]) -> dict[str, int]:
    totals: Counter[str] = Counter()
    for name, values in rows.items():
        if _under(name, paths):
            totals.update(values)
    if not totals and paths != (".",):
        return {}
    for suffix in ("", "_delta"):
        totals["verification_total" + suffix] = sum(totals[k + suffix] for k in WORK)
    return dict(totals)


class Footprint(TypedDict):
    lines: dict[str, int]
    areas: dict[str, dict[str, int]]
    test_lines_per_source_line: float | None
    verification_lines_per_source_line: float | None
    largest_growth: list[dict[str, str | int]]


def footprint(project: Project, engine: str, base: str) -> Footprint:
    rows = _files(project, engine, base)
    areas = {}
    for area in project.verification[engine].areas:
        if "." not in area.paths and (counts := _sum(rows, area.paths)):
            areas[area.id] = counts
    totals = _sum(rows, (".",))
    density = (
        round(totals.get("tests", 0) / totals["source"], 3) if totals.get("source", 0) else None
    )
    growth = [
        (metrics[key + "_delta"], path)
        for path, metrics in rows.items()
        for key in WORK
        if metrics.get(key + "_delta", 0) > 0
    ]
    growth.sort(key=lambda pair: (-pair[0], pair[1]))
    return {
        "lines": totals,
        "areas": areas,
        "test_lines_per_source_line": density,
        "verification_lines_per_source_line": (
            round(totals["verification_total"] / totals["source"], 3)
            if totals.get("source", 0)
            else None
        ),
        "largest_growth": [{"path": name, "delta": delta} for delta, name in growth[:5]],
    }
