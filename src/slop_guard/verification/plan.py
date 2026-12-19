"""Compute path-dependent requirements from Git and immutable policy."""

import hashlib
import json
import os
import re
from pathlib import Path
from typing import TypedDict

from slop_guard.config import SlopGuardConfig
from slop_guard.git import GitTrustError, git_diff_changed_paths, rev_parse_commit, run_git_bytes
from slop_guard.requirements import Area


class Obligations(TypedDict):
    tests: list[str]
    checks: list[str]
    gates: list[str]
    regressions: list[list[str]]
    reports: list[str]


class Plan(Obligations):
    schema_version: int
    engine: str
    full: bool
    inactive_areas: list[str]
    base_sha: str
    policy_sha: str
    head_sha: str
    project: str
    diff_sha256: str
    changed: list[str]
    areas: dict[str, list[str]]
    lines: dict[str, list[list[int]]]
    unmapped: list[str]
    runner: list[str]
    min_tests: int
    mutation_score: float


def git(root: Path, *args: str) -> bytes:
    result = run_git_bytes(root, list(args))
    if result.returncode:
        raise GitTrustError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def _under(name: str, paths: tuple[str, ...]) -> bool:
    return any(p in {".", name} or name.startswith(p + "/") for p in paths)


def _impact(areas: tuple[Area, ...], changed: list[str]) -> dict[str, list[str]]:
    reasons = {a.id: [p for p in changed if _under(p, a.paths)] for a in areas}
    pending = [a for a in areas if reasons[a.id]]
    by_id = {a.id: a for a in areas}
    while pending:
        area = pending.pop()
        for other in area.needs:
            if not reasons[other]:
                pending.append(by_id[other])
            reasons[other].append("required by " + area.id)
    return {key: paths for key, paths in reasons.items() if paths}


def _ranges(root: Path, base: str, name: str, new: set[str]) -> list[list[int]]:
    if name in new:
        data = (root / name).read_bytes()
        return [[1, data.count(b"\n") + int(not data.endswith(b"\n"))]] if data else []
    diff = git(
        root,
        "--literal-pathspecs",
        "diff",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--text",
        "-U0",
        base,
        "--",
        name,
    )
    ranges = []
    for start, count in re.findall(rb"^@@ -[0-9,]+ \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
        length = int(count or b"1")
        if length:
            ranges.append([int(start), int(start) + length - 1])
    return ranges


def _snapshot(root: Path, changed: list[str]) -> str:
    digest = hashlib.sha256()
    for name in changed:
        path = root / name
        mode, content = 0, b""
        if path.resolve() == path and path.is_file():
            mode, content = path.stat().st_mode, path.read_bytes()
        elif path.is_symlink():
            mode, content = path.lstat().st_mode, os.fsencode(path.readlink())
        digest.update(json.dumps([name, mode, hashlib.sha256(content).hexdigest()]).encode())
    return digest.hexdigest()


def _obligations(areas: list[Area], *, code: bool, lines: bool) -> Obligations:
    tests = {test for area in areas for test in area.tests}
    red = sorted({pair for area in areas for pair in area.regressions})
    tests.update(name for name, _ in red)
    checks = sorted({check for area in areas for check in area.checks})
    gates = {gate for area in areas for gate in area.gates}
    reports = set()
    if code or tests:
        reports.add("junit.xml")
    if checks:
        reports.add("checks.xml")
    if red:
        reports.add("regressions.json")
    if lines:
        reports.add("coverage.info")
    if "mutation" in gates:
        reports.add("mutation.txt")
    if "conformance" in gates:
        reports.add("conformance.json")
    return {
        "tests": sorted(tests),
        "checks": checks,
        "gates": sorted(gates),
        "regressions": [list(pair) for pair in red],
        "reports": sorted(reports),
    }


def build_plan(
    root: Path, config: SlopGuardConfig, tip: str, base: str, *, full: bool = False
) -> Plan:
    tracked, _ = git_diff_changed_paths(root, base)
    new = {
        os.fsdecode(p)
        for p in git(
            root, "ls-files", "--others", "--exclude-per-directory=.gitignore", "-z"
        ).split(b"\0")
        if p
    }
    changed = sorted(new.union(tracked))
    policy = config.verification
    impact = _impact(policy.areas, changed)
    if full:
        for area in policy.areas:
            impact.setdefault(area.id, ["full verification"])
    selected = [a for a in policy.areas if a.id in impact]
    code = [p for p in changed if p.endswith((".py", ".pyi"))]
    production = [
        p
        for p in code
        if _under(p, config.source_roots) and not _under(p, config.test_roots) and p.endswith(".py")
    ]
    lines = {
        p: ranges
        for p in production
        if (root / p).resolve() == root / p
        and (root / p).is_file()
        and (ranges := _ranges(root, base, p, new))
    }
    unmapped = [p for p in production if not any(_under(p, a.paths) for a in selected)]
    return {
        "schema_version": 1,
        "engine": "python",
        "full": full,
        "inactive_areas": [area.id for area in policy.areas if area.id not in impact],
        "base_sha": base,
        "policy_sha": tip,
        "head_sha": rev_parse_commit(root, "HEAD"),
        "diff_sha256": _snapshot(root, changed),
        "project": git(root, "rev-parse", "--show-prefix").decode().rstrip(),
        "changed": changed,
        "areas": impact,
        "lines": lines,
        "unmapped": unmapped,
        "runner": list(policy.runner),
        "min_tests": policy.min_tests,
        "mutation_score": policy.mutation_score,
        **_obligations(selected, code=bool(code) or full, lines=bool(lines)),
    }
