"""Separate suite wall time from the cost of proving and reporting checks."""

import json
from collections import defaultdict

from slop_guard.adoption.trends import seconds
from slop_guard.junit_gate import parse_junit


def _group(phase: str) -> str:
    if phase == "prepare":
        return "preparation"
    if phase.startswith("report."):
        return "reports"
    if phase.startswith("check.challenge.") or phase.endswith(".negative"):
        return "challenges"
    if phase.startswith("check."):
        return "checks"
    return phase


def standalone(raw: str, plan: dict) -> dict[str, float]:
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    allowed = {"prepare", "setup", "suite", *("report." + name for name in plan["reports"])}
    return {k: v for k in allowed if (v := seconds(data.get(k))) is not None}


def _nested(raw: dict) -> dict:
    if report := raw.get("checks.xml"):
        return {
            p.get("name", ""): p.get("value")
            for p in parse_junit(report).findall("properties/property")
        }
    values = json.loads(raw.get("failure.json", "{}")).get("preparation", {})
    return values if isinstance(values, dict) else {}


def breakdown(phases: dict[str, float], runner: float | None, raw: dict) -> dict[str, float]:
    groups: dict[str, float] = defaultdict(float)
    for name, elapsed in phases.items():
        groups[_group(name)] += elapsed
    for key, value in _nested(raw).items():
        if not key.startswith(
            (
                "prepare.check.challenge.",
                "prepare.check.local.feedback",
                "prepare.check.adoption.ci",
            )
        ):
            continue
        phase = key.removeprefix("prepare.")
        duration = seconds(value)
        if duration is not None and duration <= phases.get(phase, -1):
            groups["preparation"] += duration
            groups[_group(phase)] -= duration
    if runner is not None and phases and sum(phases.values()) <= runner:
        groups["unattributed"] = runner - sum(phases.values())
        if "suite" in phases:
            groups["verification_overhead"] = runner - phases["suite"]
    return {key: round(value, 6) for key, value in groups.items()}


def summary(groups: dict[str, float]) -> list[str]:
    rows = []
    if "verification_overhead" in groups:
        rows.append(
            f"  Suite {groups['suite']:.3f}s · verification overhead "
            f"{groups['verification_overhead']:.3f}s"
        )
    names = ("preparation", "setup", "challenges", "checks", "reports", "unattributed")
    parts = [f"{name} {groups[name]:.3f}s" for name in names if name in groups]
    if parts:
        rows.append("  Runner breakdown  " + " · ".join(parts))
    return rows


def reused(raw: dict) -> dict[str, str]:
    return {
        key.removeprefix("reuse."): name
        for key, name in _nested(raw).items()
        if key.startswith("reuse.")
    }
