"""Local advisory measurements. History never participates in the evidence verdict."""

import hashlib
import json
import math
import os
import platform
import tempfile
from pathlib import Path
from statistics import median

from slop_guard.adoption import budgets
from slop_guard.git import run_git_bytes

MINIMUM = 10
WINDOW = 30
MAX_DURATION = 31_536_000
MAX_BYTES = 2_000_000
MATCH = ("engine", "project", "full", "profile", "runner", "tests", "checks", "gates", "reports")


def seconds(raw: object) -> float | None:
    if not isinstance(raw, (int, float, str)) or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and 0 <= value <= MAX_DURATION else None


def compare(current: dict[str, float], previous: list[dict]) -> dict[str, dict]:
    changes = {}
    for key, elapsed in current.items():
        samples = [s for row in previous if (s := seconds(row.get(key))) is not None]
        if len(samples) < MINIMUM:
            continue
        baseline = median(samples)
        mad = median(abs(sample - baseline) for sample in samples)
        margin = max(2.0, baseline * 0.2, mad * 3)
        delta = elapsed - baseline
        changes[key] = {
            "samples": len(samples),
            "median": baseline,
            "mad": mad,
            "delta": round(delta, 6),
            "margin": margin,
            "warning": elapsed > baseline + margin,
        }
    return changes


def _path(root: Path, plan: dict, runner: str) -> Path:
    selection = [runner, *[plan.get(key) for key in MATCH], sorted(plan["areas"])]
    key = hashlib.sha256(json.dumps(selection, sort_keys=True).encode()).hexdigest()[:24]
    git = run_git_bytes(root, ["rev-parse", "--absolute-git-dir"])
    if git.returncode:
        msg = "Git history directory unavailable."
        raise OSError(msg)
    return Path(os.fsdecode(git.stdout.rstrip(b"\n"))) / f"slop-guard-times-{key}.json"


def _read(path: Path) -> list[dict]:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        msg = "Invalid performance history location."
        raise OSError(msg)
    if not path.exists():
        return []
    if path.stat().st_size > MAX_BYTES:
        msg = "Performance history too large."
        raise ValueError(msg)
    data = json.loads(path.read_bytes())
    if not isinstance(data, list) or not all(isinstance(v, dict) for v in data):
        msg = "Invalid performance history."
        raise ValueError(msg)
    return data[-WINDOW:]


def _write(path: Path, rows: list[dict]) -> None:
    data = json.dumps(rows[-WINDOW:], allow_nan=False).encode()
    if len(data) > MAX_BYTES:
        msg = "Performance history too large."
        raise ValueError(msg)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(data)
    Path(stream.name).replace(path)


def trends(
    root: Path,
    plan: dict,
    times: dict[str, float],
    *,
    record: bool,
    limits: budgets.Limits | None = None,
) -> dict:
    runner = (
        os.environ.get("SLOP_GUARD_RUNNER_CLASS") or f"{platform.system()}-{platform.machine()}"
    )
    try:
        path = _path(root, plan, runner)
        rows = _read(path)
        current = limits or {}
        previous = next((row["budgets"] for row in rows if row.get("budgets")), {})
        changes = budgets.changes(previous, current, "local_history")
        comparable = [row for row in rows if row.get("budgets", {}) == current]
        if record:
            _write(path, [*rows, {**times, "budgets": current}])
        return {
            "runner_class": runner,
            "previous_runs": len(comparable),
            "budget_changes": changes,
            "minimum_runs": MINIMUM,
            "phases": compare(times, comparable),
        }
    except (OSError, TypeError, ValueError, AttributeError, RecursionError):
        return {"runner_class": runner, "unavailable": True}
