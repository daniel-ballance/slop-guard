"""Read the candidate verification policy for approved additions and classification advice."""

import posixpath
from dataclasses import replace
from pathlib import Path
from typing import TypedDict

from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.git import GitTrustError
from slop_guard.requirements import Area, Verification

NEXT_STEP = (
    "Land the path mapping with its approval on the base branch first, or keep a baseline area "
    "over the source root there, then refresh this plan. "
    "Approving this diff does not classify these files."
)
Additions = dict[str, dict[str, list[object]]]


class Group(TypedDict):
    scope: str
    status: str
    files: list[str]
    candidate_areas: list[str]
    new_areas: list[str]


class Classification(TypedDict):
    policy_sha: str
    groups: list[Group]
    next: str


def candidate_policy(root: Path, base: SlopGuardConfig) -> tuple[str | None, Verification | None]:
    try:
        head = load_config(root, base_files=base.base_files)
    except (GitTrustError, OSError, RecursionError, TypeError, ValueError):
        return None, None
    return head.policy_path, head.verification


def _extra[T](base: tuple[T, ...], head: tuple[T, ...]) -> tuple[T, ...]:
    return tuple(dict.fromkeys(item for item in head if item not in base))


def _extend(area: Area, other: Area) -> tuple[Area, dict[str, list[object]]]:
    tests = _extra(area.tests, other.tests)
    checks = _extra(area.checks, other.checks)
    gates = _extra(area.gates, other.gates)
    known = {name for name, _ in area.regressions}
    red = tuple(
        pair for pair in _extra(area.regressions, other.regressions) if pair[0] not in known
    )
    selects = _extra(area.paths, other.paths)
    merged = replace(
        area,
        selects=selects,
        tests=(*area.tests, *tests),
        checks=(*area.checks, *checks),
        gates=(*area.gates, *gates),
        regressions=(*area.regressions, *red),
    )
    added: dict[str, list[object]] = {
        "paths": list(selects),
        "tests": list(tests),
        "checks": list(checks),
        "gates": list(gates),
        "regressions": [list(pair) for pair in red],
    }
    return merged, {key: items for key, items in added.items() if items}


def with_approved_additions(
    base: Verification, head: Verification
) -> tuple[Verification, Additions]:
    """Keep every base requirement and add what the approved candidate adds to base areas.

    Added paths select the area for matching changes. Only base paths classify a file.
    """
    proposed = {area.id: area for area in head.areas}
    areas: list[Area] = []
    additions: Additions = {}
    for area in base.areas:
        other = proposed.get(area.id)
        merged, added = _extend(area, other) if other is not None else (area, {})
        if added:
            additions[area.id] = added
        areas.append(merged)
    return replace(base, areas=tuple(areas)), additions


def _matches(name: str, prefix: str) -> bool:
    return prefix in {".", name} or name.startswith(prefix + "/")


def classification(
    unmapped: list[str], tip: str, base: Verification, head: Verification | None
) -> Classification:
    known = {area.id for area in base.areas}
    groups: dict[tuple[str, tuple[str, ...]], list[str]] = {}
    for name in unmapped:
        hits = [
            (prefix, area.id)
            for area in (head.areas if head is not None else ())
            for prefix in area.paths
            if _matches(name, prefix)
        ]
        scope = min(
            (prefix for prefix, _ in hits),
            key=lambda p: (len(p), p),
            default=posixpath.dirname(name) or ".",
        )
        groups.setdefault((scope, tuple(sorted({area for _, area in hits}))), []).append(name)
    rows: list[Group] = [
        {
            "scope": scope,
            "status": "candidate_only" if areas else "absent",
            "files": files,
            "candidate_areas": list(areas),
            "new_areas": [area for area in areas if area not in known],
        }
        for (scope, areas), files in sorted(groups.items())
    ]
    return {"policy_sha": tip, "groups": rows, "next": NEXT_STEP}


def classification_errors(report: Classification) -> list[str]:
    tip = report["policy_sha"][:10]
    errors = []
    for group in report["groups"]:
        files, areas = group["files"], group["candidate_areas"]
        proposal = (
            f" The candidate maps them to {', '.join(areas)}. Once approved that selects those "
            "requirements, but only the base policy classifies files."
            if areas
            else ""
        )
        errors.append(
            f"Owner classification needed for {len(files)} file(s) under {group['scope']}: "
            f"{', '.join(files)}. No area in the base policy ({tip}) matches.{proposal}"
        )
    return [*errors, NEXT_STEP]
