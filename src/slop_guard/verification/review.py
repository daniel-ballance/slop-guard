"""Consolidate the owner handoff from protected checks across a mixed repository."""

import json
import posixpath
from pathlib import Path


def _entries(report: Path) -> list[tuple[str, str, str, str]]:
    data = json.loads(report.read_bytes())
    if not isinstance(data, dict) or not isinstance(data.get("violations"), list):
        msg = f"Expected check or plan JSON in {report}"
        raise TypeError(msg)
    context = data.get("plan", data)
    if not isinstance(context, dict) or context.get("engine") not in ("python", "ts"):
        msg = f"Missing engine in {report}"
        raise ValueError(msg)
    engine = context["engine"]
    prefix = context.get("project") or "."
    rows = []
    for item in data["violations"]:
        if not isinstance(item, dict) or item.get("rule") != "protected-config-modified":
            continue
        if not isinstance(item.get("path"), str):
            msg = "Missing protected path"
            raise TypeError(msg)
        path = posixpath.normpath(posixpath.join(prefix, item["path"]))
        label = {"upstream_only": "sync", "invalid_proposal": "fix"}.get(
            item.get("reason"), "review"
        )
        rows.append((path, label, item.get("change") or "record", f"{engine} ({prefix})"))
    return [*rows, *_unclassified(data.get("classification"), prefix, engine)]


def _unclassified(advice: object, prefix: str, engine: str) -> list[tuple[str, str, str, str]]:
    groups = advice.get("groups", []) if isinstance(advice, dict) else []
    if not isinstance(groups, list):
        msg = "Expected classification groups"
        raise TypeError(msg)
    rows = []
    for group in groups:
        scope = group.get("scope") if isinstance(group, dict) else None
        status = group.get("status") if isinstance(group, dict) else None
        if not isinstance(scope, str) or not isinstance(status, str):
            msg = "Missing classification scope or status"
            raise TypeError(msg)
        path = posixpath.normpath(posixpath.join(prefix, scope))
        rows.append((path, "classify", status, f"{engine} ({prefix})"))
    return rows


def review(reports: list[str]) -> dict[str, object]:
    changes: dict[tuple[str, str, str], set[str]] = {}
    for report in reports:
        for path, action, kind, engine in _entries(Path(report)):
            changes.setdefault((path, action, kind), set()).add(engine)
    rows = [
        {"path": path, "action": action, "change": kind, "engines": sorted(engines)}
        for (path, action, kind), engines in sorted(changes.items())
    ]
    return {"schema_version": 1, "paths": rows}


def render_review(data: dict[str, object]) -> str:
    rows = data["paths"]
    if not isinstance(rows, list):
        raise TypeError
    output = [
        f"{row['action']}  {row['change']}  {row['path']}  ·  {', '.join(row['engines'])}"
        for row in rows
    ]
    if any(row["action"] == "sync" for row in rows):
        output.append("Sync target-only changes first, then rerun both protected checks.")
    if any(row["action"] == "classify" for row in rows):
        output.append("Map unclassified paths in the base policy before requesting approval.")
    if any(row["action"] == "review" for row in rows):
        output.append("Owner review required. Keep a separate approval for each engine and root.")
    return "\n".join(output) or "No protected changes reported."
