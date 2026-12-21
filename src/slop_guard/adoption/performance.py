"""Read timing signals only after evidence reconciliation, outside the gate verdict."""

import contextlib
import hashlib
import json
import os
import tomllib
from collections import defaultdict
from pathlib import Path
from xml.etree.ElementTree import ParseError

from slop_guard.adoption import (
    boundaries,
    budgets,
    costs,
    deadlines,
    layers,
    noise,
    rule_review,
    rules,
    workloads,
)
from slop_guard.adoption.diagnostics import GUIDANCE, diagnose, failed_cases
from slop_guard.adoption.footprint import Footprint, footprint
from slop_guard.adoption.inventory import Project, read, table
from slop_guard.adoption.trends import MINIMUM, seconds, trends
from slop_guard.git import GitTrustError
from slop_guard.junit_gate import parse_junit

TOP = 5
SLOW_CHECK = 2.0


def _samples(raw: str, *, checks: bool) -> dict[str, float]:
    values = {}
    if not raw:
        return values
    try:
        root = parse_junit(raw)
    except ParseError:
        return {}
    for case in root.iter():
        if case.tag.rsplit("}", 1)[-1].lower() != "testcase":
            continue
        name = case.get("name", "")
        owner = case.get("classname", "")
        label = f"{owner}::{name}" if owner and not checks else name
        if name and (duration := seconds(case.get("time"))) is not None:
            values[label] = duration
    return values


def _phases(raw: str, plan: dict) -> dict[str, float]:
    phases = {
        "check." + key: value
        for key, value in _samples(raw, checks=True).items()
        if key in plan["checks"]
    }
    if raw:
        allowed = {"prepare", "setup", "suite", *("report." + name for name in plan["reports"])}
        for item in parse_junit(raw).findall("properties/property"):
            key = item.get("name", "")
            if key in allowed and (value := seconds(item.get("value"))) is not None:
                phases[key] = value
    return phases


def _tasks(project: Project, plan: dict) -> dict:
    tasks = tomllib.loads(read(project.root, "verification/guard-tasks.toml"))
    return table(tasks.get(plan["engine"], {}))


def _duplicates(commands: dict, plan: dict) -> list[list[str]]:
    groups: dict[str, list[str]] = defaultdict(list)
    for key in plan["checks"]:
        if key.startswith("challenge.") or key.endswith(".negative"):
            continue
        if isinstance(commands.get(key), list):
            groups[json.dumps(commands[key])].append(key)
    return [labels for labels in groups.values() if len(labels) > 1]


def _reports(item: dict, plan: dict) -> tuple[dict, float | None]:
    receipt = json.loads(Path(item["receipt"]).read_bytes())
    reports = table(receipt["reports"])
    checked = {key: value for key, value in reports.items() if isinstance(value, str)}
    if not item.get("ok") and (
        receipt.get("report_sha256") != item["report_sha256"]
        or seconds(receipt.get("runner_seconds")) is None
        or any(
            os.getenv(var) is not None and receipt.get(key) != os.getenv(var)
            for var, key in (("GITHUB_RUN_ID", "run_id"), ("GITHUB_RUN_ATTEMPT", "attempt"))
        )
    ):
        msg = "Cannot reconcile failed verification receipt."
        raise ValueError(msg)
    if receipt["plan"] != plan or any(
        hashlib.sha256(checked[name].encode()).hexdigest() != digest
        for name, digest in item["report_sha256"].items()
    ):
        msg = "Evidence changed before performance review."
        raise ValueError(msg)
    return {key: checked[key] for key in item["report_sha256"]}, seconds(
        receipt.get("runner_seconds")
    )


def _advice(phases: dict[str, float], duplicates: list[list[str]], baseline: dict) -> list[str]:
    advice = []
    for key, comparison in baseline.get("phases", {}).items():
        if comparison["warning"]:
            advice.append(
                f"{key} took {comparison['delta']:.2f}s longer than its "
                f"{comparison['median']:.2f}s median over {comparison['samples']} runs."
            )
    advice.extend(
        f"Check whether {', '.join(group)} need identical commands." for group in duplicates[:TOP]
    )
    if phases.get("check.challenge.terminal", 0) > SLOW_CHECK:
        advice.append(
            "Prefer probe_delay_ms and budget_ms on one successful terminal case. Omit "
            "timeout_ms there to allow the full budget plus measured tmux overhead. "
            "For custom checks use {{once}} in a "
            "slow or defect edit to delay just one invocation. Stop on the intended "
            "failure. Keep all passing cases and compare the whole challenge."
        )
    if any(
        name.startswith(("check.challenge.", "check.adoption."))
        and name.split(".")[2] in {"terminal", "performance"}
        for name in phases
    ):
        advice.append(
            "Preserve the startup requirement and measured command during optimization. "
            "Before tightening a terminal deadline, prove a slow success within the supported "
            "budget and rejection beyond it with the same check. Keep the original budget "
            "even if warm startup looks faster. Keep the deadline if unproven."
        )
    if any(
        elapsed > SLOW_CHECK and "performance" in name.split(".")
        for name, elapsed in phases.items()
    ):
        advice.append(
            "Prefer budget_ms on a terminal case or a startup table with argv, output "
            "and budget_ms. For custom drivers use slow_ms and defect_ms for budget "
            "comparisons. The same check accepts --guard-elapsed-ms=N. Keep real startup "
            "measurement and a bounded hang check. See ADOPTION.md."
        )
    return advice


def _size_advice(size: Footprint) -> list[str]:
    lines = size["lines"]
    advice = []
    if lines.get("tests_delta", 0) < 0 <= lines["verification_total_delta"]:
        advice.append(
            "Test files shrank but combined verification did not. Review helper and "
            "configuration growth before claiming savings."
        )
    if lines.get("unmeasured_files", 0):
        advice.append("Partial line counts. Review skipped binary or oversized files separately.")
    return advice


def _settings(project: Project, engine: str) -> dict:
    if rules.MANIFEST in project.files:
        with contextlib.suppress(OSError, TypeError, ValueError, RecursionError):
            return rules.settings_for(project, engine)
    return {}


def recommendations(project: Project, engine: str) -> list[str]:
    notes = boundaries.advice(project, engine)
    with contextlib.suppress(OSError, TypeError, ValueError, RecursionError, OverflowError):
        settings = _settings(project, engine)
        notes.extend(deadlines.advice(deadlines.compare(project, settings)))
        notes.extend(deadlines.probe_advice(settings))
        notes.extend(deadlines.precision_advice(project, settings))
        notes.extend(rule_review.warnings(project, engine, settings))
        notes.extend(layers.advice(layers.review(project, settings, {}, "")))
    return notes


def pending(project: Project, reports: dict) -> list[str]:
    return [
        note
        for engine in project.engines
        if "advice" not in reports.get(engine, {}).get("performance", {})
        for note in recommendations(project, engine)
    ]


def _review(
    project: Project, item: dict, raw: dict, tasks: dict, phases: dict
) -> tuple[dict, list[str], budgets.Limits]:
    plan = item["plan"]
    engine = plan["engine"]
    settings = _settings(project, engine)
    details = {}
    notes = boundaries.advice(project, engine)
    with contextlib.suppress(
        OSError, TypeError, ValueError, RecursionError, OverflowError, AttributeError
    ):
        mapping = layers.review(project, settings, item, raw.get("checks.xml", ""))
        notes.extend(layers.advice(mapping))
        details["layers"] = mapping
        limits = deadlines.compare(project, settings, raw.get("checks.xml", ""))
        notes.extend(deadlines.advice(limits))
        notes.extend(deadlines.probe_advice(settings))
        notes.extend(deadlines.precision_advice(project, settings))
        notes.extend(rule_review.warnings(project, engine, settings))
        details["deadlines"] = limits
        repeat = workloads.review(project, plan, tasks, settings, phases)
        notes.extend(workloads.advice(repeat))
        details["repeated_work"] = repeat
    return details, notes, budgets.limits(settings)


def _measure(project: Project, item: dict, *, record: bool) -> dict:
    plan = item["plan"]
    raw, elapsed = _reports(item, plan)
    phases = _phases(raw.get("checks.xml", ""), plan)
    if "timings.json" in raw and "checks.xml" not in plan["reports"]:
        phases = costs.standalone(raw["timings.json"], plan)
    times = _samples(raw.get("junit.xml", ""), checks=False)
    slow = sorted(times.items(), key=lambda pair: (-pair[1], pair[0]))[:TOP]
    tests = item.get("observed", {}).get("junit", {}).get("executed")
    size = footprint(project, plan["engine"], plan["base_sha"])
    tasks = _tasks(project, plan)
    commands = table(tasks.get("checks", {}))
    reused = costs.reused(raw)
    duplicates = _duplicates({k: v for k, v in commands.items() if k not in reused}, plan)
    failed = failed_cases(raw.get("junit.xml", "")) if not item.get("ok") else []
    failure = None
    if not item.get("ok"):
        failure = diagnose(project, plan, raw, commands, failed)
        phases.update(failure.pop("phase_seconds"))
    values = {**phases, **({"runner": elapsed} if elapsed is not None else {})}
    details, notes, limits = _review(project, item, raw, tasks, phases)
    groups = costs.breakdown(phases, elapsed, raw)
    details["breakdown_seconds"] = groups
    values.update({f"total.{k}": v for k, v in groups.items() if k not in phases})
    baseline = (
        {}
        if failure is not None
        else trends(
            project.root, plan, values, record=record and elapsed is not None, limits=limits
        )
    )
    advice = _advice(phases, duplicates, baseline) + _size_advice(size)
    changes = budgets.against_base(project.root, plan, limits) + baseline.pop("budget_changes", [])
    details["budget_changes"] = changes
    advice[:0] = budgets.advice(changes)
    advice.extend(noise.advice(failure or {}))
    advice.extend(notes)
    if failure is not None and failure["kind"] in GUIDANCE:
        advice.insert(0, GUIDANCE[failure["kind"]])
    return {
        "advisory": True,
        **details,
        **({"failure": failure} if failure is not None else {}),
        "runner_seconds": elapsed,
        "phase_seconds": dict(sorted(phases.items(), key=lambda pair: -pair[1])),
        "tests": {
            "executed": tests,
            **({"failed": failed[:TOP]} if failure is not None else {}),
            "timed": len(times),
            "summed_seconds": round(sum(times.values()), 6) if times else None,
            "slowest": [{"case": name, "seconds": value} for name, value in slow],
        },
        "footprint": size,
        "reused_checks": reused,
        "repeated_commands": duplicates,
        "history": baseline,
        "advice": advice,
    }


def attach(project: Project, command: str, reports: dict) -> None:
    for item in reports.values():
        if not item.get("receipt"):
            continue
        try:
            item["performance"] = _measure(
                project, item, record=command in {"verify", "resume", "adopt"}
            )
        except (
            OSError,
            TypeError,
            ValueError,
            KeyError,
            ParseError,
            GitTrustError,
            RecursionError,
        ):
            item["performance"] = {"advisory": True, "unavailable": True}


def summary(data: object) -> list[str]:
    if not isinstance(data, dict):
        return []
    if data.get("unavailable"):
        return ["Performance  measurements unavailable"]
    duration = data["runner_seconds"]
    elapsed = f"{duration:.2f}s" if duration is not None else "unknown"
    lines = data["footprint"]["lines"]
    size = " · ".join(
        f"{key} {lines[key]} ({lines.get(key + '_delta', 0):+d})"
        for key in ("source", "tests", "verification", "configuration", "snapshots")
        if key in lines
    )
    rows = [f"Performance  runner {elapsed} · advisory"]
    if data.get("reused_checks"):
        rows.append(f"  Reused positive commands for {', '.join(data['reused_checks'])}")
    rows.extend(costs.summary(data.get("breakdown_seconds", {})))
    rows.append(f"  Lines vs base  {size}")
    rows.append(
        f"  Total verification  {lines['verification_total']} lines "
        f"({lines['verification_total_delta']:+d}) including tests, scripts, config and snapshots"
    )
    rows.extend(
        f"  Growth  {change['path']} (+{change['delta']})"
        for change in data["footprint"]["largest_growth"][:3]
    )
    if failure := data.get("failure"):
        phase = failure["phase"] or "verification"
        duration = failure["seconds"]
        timing = f"  {duration:.3f}s" if duration is not None else ""
        rows.append(f"  Failed  {phase}{timing}  {failure['kind']}")
        rows.extend(noise.summary(failure))
        for case in data["tests"]["failed"][:3]:
            duration = case["seconds"]
            timing = f"  {duration:.3f}s" if duration is not None else ""
            rows.append(f"  Failed test  {case['case']}{timing}")
    for name, value in list(data["phase_seconds"].items())[:3]:
        rows.append(f"  Phase  {name}  {value:.3f}s")
    rows.extend(
        f"  Terminal case {case['terminal_case']}  {case['timeout_ms']} ms automatic "
        f"deadline · {case['overhead_ms']} ms measured overhead"
        for case in data.get("deadlines", [])
        if case.get("automatic") and case["overhead_ms"] is not None
    )
    tests = data["tests"]
    if tests["executed"] is not None:
        rows.append(f"  Test timings  {tests['timed']} of {tests['executed']} cases")
    rows.extend(f"  Test  {case['case']}  {case['seconds']:.3f}s" for case in tests["slowest"][:3])
    history = data["history"]
    if "previous_runs" in history:
        rows.append(f"  History  {history['previous_runs']} prior runs · {MINIMUM} for warnings")
    rows.extend("  Review  " + advice for advice in data["advice"])
    return rows
