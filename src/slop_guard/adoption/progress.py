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
    local_complete: bool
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
    actionable = [key for key in pending if key not in blocked]
    rationale = {key: needed[key] for key in pending if key in needed}
    interfaces_verified = all(item["verified"] for item in shipped)
    return {
        "complete": replay and not pending and interfaces_verified,
        "local_complete": replay and not actionable and not rationale and interfaces_verified,
        "replay_passed": replay,
        "local_controls": verified,
        "challenged": [str(r["id"]) for r in rows if r["challenged"]],
        "unprobed_checks": [
            str(r["id"])
            for r in rows
            if r["selected"] and r["state"] == "enforced" and not r["challenged"]
        ],
        "rationale_needed": rationale,
        "pending": pending,
        "actionable": actionable,
        "blocked": blocked,
        "interfaces": shipped,
    }


def next_task(
    rows: list[dict[str, object]], state: Progress, after: str | None
) -> dict[str, object] | None:
    start = 0 if after is None else 1 + next(i for i, r in enumerate(rows) if r["id"] == after)
    return next((row for row in rows[start:] if row["id"] in state["actionable"]), None)


def _completion_lines(state: Progress) -> list[str]:
    if state["local_complete"]:
        return [
            "Local adoption complete (0 actionable tasks remaining).",
            "Full adoption  incomplete",
        ]
    if pending_count := len(state["pending"]):
        noun = "capability" if pending_count == 1 else "capabilities"
        heading = f"Full adoption  incomplete  ·  {pending_count} {noun} pending"
    else:
        heading = "Full adoption  incomplete"
    if not state["replay_passed"]:
        detail = "Local adoption unconfirmed. Full replay is required."
    elif state["actionable"] or state["rationale_needed"]:
        detail = "Configured checks passed. Continue the remaining adoption work."
    else:
        detail = "Configured checks passed. Verify the remaining shipped interfaces."
    return [heading, detail]


def _deferred_lines(blocked: dict[str, str]) -> list[str]:
    external = sum(key in EXTERNAL for key in blocked)
    waiting = len(blocked) - external
    noun = "control" if external == 1 else "controls"
    suffix = f" ({waiting} waiting on owner approval)" if waiting else ""
    return [
        "Deferred  " + ", ".join(blocked),
        f"  {external} external/owner {noun} cannot be verified from repository files{suffix}.",
        "  There is no in-repo approval file. Confirm out of band; see ADOPTION.md.",
        *(f"  {key}  {reason}" for key, reason in blocked.items()),
    ]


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
    lines.extend(_completion_lines(state))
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
        lines.extend(_deferred_lines(state["blocked"]))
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
