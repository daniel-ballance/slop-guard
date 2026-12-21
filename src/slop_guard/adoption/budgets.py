"""Keep changes to startup requirements separate from verification speedups."""

import hashlib
import json
import tomllib
from pathlib import Path

from slop_guard.adoption import startup
from slop_guard.adoption.inventory import table
from slop_guard.git import GitTrustError, git_show_optional_at_commit

MANIFEST = "verification/guard-rules.toml"
type Limits = dict[str, list[int]]


def limits(settings: dict) -> Limits:
    result: Limits = {}
    for probe in [*settings.get("probe", []), *startup.cases(settings)]:
        if "budget_ms" in probe and "argv" in probe:
            key = hashlib.sha256(json.dumps(probe["argv"]).encode()).hexdigest()
            result.setdefault(key, []).append(probe["budget_ms"])
    return {key: sorted(values) for key, values in result.items()}


def changes(before: Limits, current: Limits, origin: str) -> list[dict]:
    if not before:
        return []
    return [
        {
            "source": origin,
            "command_id": key[:12],
            "before_ms": before.get(key, []),
            "after_ms": current.get(key, []),
        }
        for key in sorted(before.keys() | current.keys())
        if before.get(key) != current.get(key)
    ]


def against_base(root: Path, plan: dict, current: Limits) -> list[dict]:
    try:
        raw = git_show_optional_at_commit(root, plan["base_sha"], MANIFEST)
        section = table(tomllib.loads(raw or "").get(plan["engine"], {}))
        return changes(limits(section), current, "git_base")
    except (GitTrustError, ValueError, TypeError, KeyError, OSError, RecursionError):
        return [{"source": "git_base", "unavailable": True}]


def advice(rows: list[dict]) -> list[str]:
    notes = []
    for row in rows:
        if row.get("unavailable"):
            notes.append("Startup budgets at the Git base could not be compared.")
            continue
        previous = ", ".join(map(str, row["before_ms"])) or "unbound"
        current = ", ".join(map(str, row["after_ms"])) or "unbound"
        notes.append(
            f"Startup requirement changed ({row['source']}, {row['command_id']}) "
            f"from {previous} to {current} ms. Restore the original command and budget "
            "for a timing comparison. Review any requirement change separately with the owner."
        )
    return notes[:3]
