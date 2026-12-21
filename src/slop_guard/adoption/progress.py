"""Keep pending owner decisions visible while advancing independent repository work."""

from typing import TypedDict

from slop_guard.adoption import rule_review
from slop_guard.adoption.engines import Reports
from slop_guard.adoption.interfaces import InterfaceStatus, interfaces
from slop_guard.adoption.inventory import Project

EXTERNAL = {
    "ownership": "Maintainers and hosted merge rules",
    "isolation": "Runner permissions and isolation boundaries",
    "benchmarks": "Dedicated benchmark environment",
    "model": "Owner approval of model scope",
    "proof": "Owner approval of formal claims",
    "review": "Effective review practice",
    "metrics": "Operating history",
    "rollout": "Deployment and rollback authority",
    "automation": "Approval of automation permissions",
}


class Progress(TypedDict):
    complete: bool
    replay_passed: bool
    local_controls: dict[str, str]
    challenged: list[str]
    unprobed_checks: list[str]
    rationale_needed: dict[str, list[str]]
    pending: list[str]
    actionable: list[str]
    blocked: dict[str, str]
    interfaces: list[InterfaceStatus]


def progress(project: Project, rows: list[dict[str, object]], reports: Reports) -> Progress:
    verified = {str(r["id"]): str(r["local_control"]) for r in rows if r.get("local_control")}
    replay = bool(project.engines) and all(
        reports.get(engine, {}).get("ok") is True for engine in project.engines
    )
    needed = rule_review.pending(project, missing_boundary=replay and "composition" not in verified)
    pending = [
        str(row["id"])
        for row in rows
        if row["selected"]
        and row["id"] != "inventory"
        and (
            row["id"] in needed
            or (row["id"] not in verified and row["state"] not in {"verified", "enforced"})
        )
    ]
    blocked = {key: EXTERNAL[key] for key in pending if key in EXTERNAL}
    if "conformance" in pending and "model" in blocked:
        blocked["conformance"] = "Waiting for the owner-approved model"
    shipped = interfaces(project, reports)
    return {
        "complete": replay and not pending and all(i["verified"] for i in shipped),
        "replay_passed": replay,
        "local_controls": verified,
        "challenged": [str(r["id"]) for r in rows if r["challenged"]],
        "unprobed_checks": [
            str(r["id"])
            for r in rows
            if r["selected"] and r["state"] == "enforced" and not r["challenged"]
        ],
        "rationale_needed": {key: needed[key] for key in pending if key in needed},
        "pending": pending,
        "actionable": [key for key in pending if key not in blocked],
        "blocked": blocked,
        "interfaces": shipped,
    }


def next_task(
    rows: list[dict[str, object]], state: Progress, after: str | None
) -> dict[str, object] | None:
    start = 0 if after is None else 1 + next(i for i, r in enumerate(rows) if r["id"] == after)
    return next((row for row in rows[start:] if row["id"] in state["actionable"]), None)


def summary(state: Progress) -> list[str]:
    lines = [f"Checked locally  {key}  {note}" for key, note in state["local_controls"].items()]
    for problems in state["rationale_needed"].values():
        lines.extend("Rule review  " + p for p in problems)
    if state["unprobed_checks"]:
        lines.append(
            "Project pairs without scanner challenges  " + ", ".join(state["unprobed_checks"])
        )
        lines.append(
            "Run the real command on a passing control, then a targeted defect. Require the "
            "diagnostic and target file. Reject crashes and setup errors. See ADAPTERS.md."
        )
    if state["complete"]:
        return [
            *lines,
            "Full adoption  complete for selected local evidence. Confirm hosted controls.",
        ]
    lines.append(f"Full adoption  incomplete  ·  {len(state['pending'])} capabilities pending")
    if state["replay_passed"]:
        lines.append("Configured checks passed. Continue the remaining adoption work.")
    for surface in state["interfaces"]:
        status = "verified" if surface["verified"] else "configured"
        if not surface["required"]:
            status = "missing required check"
        lines.append(f"Installed  {surface['check']}  {status}  {', '.join(surface['names'])}")
        if surface["guidance"]:
            lines.append("  " + surface["guidance"])
    if state["actionable"]:
        lines.append("Local work  " + ", ".join(state["actionable"]))
    if state["blocked"]:
        lines.append("Deferred  " + ", ".join(state["blocked"]))
        lines.extend(f"  {key}  {reason}" for key, reason in state["blocked"].items())
    return lines


def task_lines(command: str, task: dict[str, object] | None) -> list[str]:
    if task is not None:
        return [
            "",
            f"Next  {task['id']}  ·  {task['action']}",
            f"Verify  {task['verify']}",
            f"Negative  {task['negative']}",
            f"Owner  {task['owner']}",
        ]
    if command == "next":
        return ["No pending task in this local selection. Check deferred decisions and evidence."]
    return []
