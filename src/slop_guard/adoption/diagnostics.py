"""Explain a failed run without treating diagnostics as passing evidence."""

import json
from xml.etree.ElementTree import ParseError

from slop_guard.adoption import automation, noise, rules
from slop_guard.adoption.inventory import Project, read, table
from slop_guard.adoption.local import FailureKind
from slop_guard.adoption.trends import seconds
from slop_guard.junit_gate import classify_testcase, parse_junit

GUIDANCE = {
    "stale_probe": "Update current and defect together after edits. Keep the expected failure.",
    "preparation_failed": "Fix the frozen install in prepare before interpreting any probe.",
    "failed_control": "Fix the passing control before evaluating the injected defect.",
    "missed_defect": "The check accepted the injected defect. Verify its scope and assertions.",
    "wrong_failure": "The diagnostic did not distinguish the defect. Check the failure reason.",
    "contract_mismatch": "The installed result differs from the declared public example.",
    "test_failure": "Inspect the failed assertion and reproduce it on the unchanged base.",
    "test_error": "Resolve the test error before interpreting the result.",
    "probe_error": "The probe could not establish the expected rejection. Inspect its setup.",
    "brittle_check": "A project script failed after a neutral rename. Avoid quoting local names.",
    "disconnected_negative": "A negative passed with its positive check disabled. Share it.",
    "ci_failed": "The project's own CI fails on this candidate. Fix what it reports first.",
}


def failed_cases(raw: str) -> list[dict]:
    if not raw:
        return []
    try:
        root = parse_junit(raw)
    except ParseError:
        return []
    failures = []
    for case in root.iter():
        if case.tag.rsplit("}", 1)[-1].lower() != "testcase":
            continue
        _, failed, error = classify_testcase(case)
        if failed or error:
            name = "::".join(filter(None, [case.get("classname"), case.get("name")]))
            kind = "test_error" if error else "test_failure"
            failures.append({"case": name, "kind": kind, "seconds": seconds(case.get("time"))})
    return sorted(failures, key=lambda f: -(f["seconds"] or 0))


def _check_kind(project: Project, plan: dict, name: str, command: object, code: int | None) -> str:
    engine = plan["engine"]
    if name.startswith("local.feedback"):
        expected = automation.commands(project, engine).get(name)
        managed = (
            expected is not None and command == expected and automation.generated_local(project)
        )
    elif name.startswith(("challenge.", "contract.")) or name == "adoption.ci":
        managed = (
            command == rules.command(engine, name.removeprefix("adoption."))
            and read(project.root, rules.BRIDGE) == rules.LAUNCH
        )
    else:
        return "check_failed"
    if managed and code is not None and code in FailureKind:
        return FailureKind(code).name.lower()
    return "check_failed" if name.startswith(("contract.", "adoption.")) else "probe_error"


def diagnose(project: Project, plan: dict, raw: dict, commands: dict, failed: list[dict]) -> dict:
    info = table(json.loads(raw.get("failure.json", "{}")))
    phase = info.get("phase")
    code = info.get("exit_code")
    code = code if type(code) is int else None
    allowed = {"prepare", "setup", "suite", *("check." + k for k in plan["checks"])}
    allowed.update("report." + name for name in plan["reports"])
    times = {k: seconds(v) for k, v in table(info.get("phase_seconds", {})).items() if k in allowed}
    phase = phase if isinstance(phase, str) and phase in times else None
    kind = "command_failed" if phase is not None else "verification_failed"
    if phase is not None and phase.startswith("check."):
        name = phase.removeprefix("check.")
        kind = _check_kind(project, plan, name, commands.get(name), code)
    elif phase == "prepare":
        kind = "preparation_failed"
    elif failed and phase in (None, "suite"):
        kind = "test_error" if any(f["kind"] == "test_error" for f in failed) else "test_failure"
        phase = "suite"
    counts = noise.measure(info, failed) if phase == "suite" else {}
    return {
        **({"noise": counts} if counts else {}),
        "kind": kind,
        "phase": phase,
        "seconds": times.get(phase) if phase is not None else None,
        "exit_code": code,
        "phase_seconds": {k: v for k, v in times.items() if v is not None},
    }
