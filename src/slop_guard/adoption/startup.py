"""Measure one CLI invocation and exercise its inclusive limit with exact durations."""

import time
from pathlib import Path

from slop_guard.adoption.local import CheckError, FailureKind, _run

NS_PER_MS = 1_000_000
COMMAND_TIMEOUT_MS = 120_000
LIMIT = "startup budget exceeded"


def cases(settings: dict) -> list[dict]:
    inline = [case for case in settings.get("terminal", []) if "budget_ms" in case]
    if "startup" in settings:
        inline.append(settings["startup"])
    return inline


def validate(settings: dict) -> None:
    checks = cases(settings)
    if not checks:
        return
    if len(checks) != 1:
        msg = "Choose one startup budget per engine, inline or in startup."
        raise ValueError(msg)
    case = checks[0]
    if "startup" in settings and (
        not isinstance(case, dict) or case.keys() - {"argv", "output", "contains", "budget_ms"}
    ):
        msg = "Use argv, budget_ms and output or contains in startup."
        raise ValueError(msg)
    args = case.get("argv")
    budget = case.get("budget_ms")
    expected = case.get("output", case.get("contains"))
    if (
        not isinstance(args, list)
        or not args
        or not all(isinstance(arg, str) and "\0" not in arg for arg in args)
        or not args[0]
        or type(budget) is not int
        or not 0 < budget < COMMAND_TIMEOUT_MS
        or ("output" in case) == ("contains" in case)
        or not isinstance(expected, str)
        or not expected.strip()
        or case.get("exit", 0) != 0
        or "interrupt_after" in case
    ):
        msg = "Use startup argv, output or contains and integer budget_ms below 120000."
        raise ValueError(msg)


def enforce(elapsed_ns: int, budget_ms: int) -> None:
    if elapsed_ns > budget_ms * NS_PER_MS:
        msg = f"{LIMIT}. Measured {elapsed_ns} ns, allowed {budget_ms} ms."
        raise CheckError(FailureKind.CONTRACT_MISMATCH, msg)


def measure(root: Path, case: dict) -> None:
    start = time.monotonic_ns()
    result = _run(root, case["argv"])
    elapsed = time.monotonic_ns() - start
    if result.returncode or (
        result.stdout.removesuffix("\n") != case["output"].removesuffix("\n")
        if "output" in case
        else case["contains"] not in result.stdout
    ):
        msg = f"Startup command result mismatch. Exit {result.returncode}."
        raise CheckError(FailureKind.CONTRACT_MISMATCH, msg)
    enforce(elapsed, case["budget_ms"])


def challenge(case: dict) -> None:
    budget = case["budget_ms"]
    limit = budget * NS_PER_MS
    try:
        enforce(limit, budget)
    except CheckError as exc:
        msg = "Startup rejected the exact inclusive budget."
        raise CheckError(FailureKind.FAILED_CONTROL, msg) from exc
    try:
        enforce(limit + 1, budget)
    except CheckError as exc:
        if LIMIT in str(exc):
            return
        raise CheckError(FailureKind.WRONG_FAILURE, str(exc)) from exc
    msg = "Startup accepted one nanosecond over budget."
    raise CheckError(FailureKind.MISSED_DEFECT, msg)
