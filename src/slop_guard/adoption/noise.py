"""Measure failing suites without saving their output in receipts."""

import re
import subprocess
import sys
from collections import Counter
from typing import IO

MAX_LINE = 2048
MAX_GROUPS = 512
LARGE_OUTPUT = 65536
MANY_LINES = 1000
MANY_REPEATS = 20
HEADING = re.compile(
    rb"^(?:(?:FAIL|ERROR)(?: \[[^\]]+\])?: |FAILED |not ok \d+ - |\xe2\x9c\x96 )(.+)"
)


class SuiteFailure(subprocess.CalledProcessError):
    def __init__(self, code: int, args: list[str], counts: dict[str, int]) -> None:
        super().__init__(code, args)
        self.counts = counts


def _heading(line: bytes, groups: Counter[bytes]) -> None:
    match = HEADING.match(line)
    if match:
        label = match[1].split(b" (", 1)[0].split(b"[", 1)[0]
        if label in groups or len(groups) < MAX_GROUPS:
            groups[label] += 1


def stream(output: IO[bytes]) -> dict[str, int]:
    """Both engines direct runner output to stderr. Forward it in bounded blocks."""
    size = lines = 0
    groups: Counter[bytes] = Counter()
    tail = b""
    while block := output.read(65536):
        sys.stderr.buffer.write(block)
        sys.stderr.buffer.flush()
        size += len(block)
        parts = block.split(b"\n")
        lines += len(parts) - 1
        parts[0] = tail + parts[0]
        for line in parts[:-1]:
            _heading(line[:MAX_LINE], groups)
        tail = parts[-1][:MAX_LINE]
    _heading(tail, groups)
    return {
        "output_bytes": size,
        "output_lines": lines + bool(tail),
        "largest_heading_group": max(groups.values(), default=0),
    }


def measure(info: dict, failed: list[dict]) -> dict:
    counts = {}
    raw = info.get("suite_output")
    if isinstance(raw, dict):
        for name in ("output_bytes", "output_lines", "largest_heading_group"):
            value = raw.get(name)
            if type(value) is int and value >= 0:
                counts[name] = value
    if failed:
        names = Counter(c["case"].partition(" (")[0].partition("[")[0] for c in failed if c["case"])
        counts.update(
            junit_failures=len(failed), largest_junit_group=max(names.values(), default=0)
        )
    return counts


def advice(failure: dict) -> list[str]:
    stats = failure.get("noise", {})
    notes = []
    size, lines = stats.get("output_bytes", 0), stats.get("output_lines", 0)
    if size >= LARGE_OUTPUT or lines >= MANY_LINES:
        notes.append(
            f"Large failure output ({size} bytes, {lines} lines). Keep the first diagnostic "
            "and failing input visible. Check for repeated tracebacks."
        )
    repeated = max(stats.get("largest_heading_group", 0), stats.get("largest_junit_group", 0))
    if repeated >= MANY_REPEATS:
        notes.append(
            f"Repeated failures ({repeated} in one group). Report the first counterexample "
            "per property with its inputs. Keep the passing input range and unrelated tests."
        )
    return notes


def summary(failure: dict) -> list[str]:
    stats = failure.get("noise", {})
    if not stats:
        return []
    fields = {
        "output_bytes": "bytes",
        "output_lines": "lines",
        "largest_heading_group": "in largest heading group",
        "junit_failures": "JUnit failures",
        "largest_junit_group": "in largest JUnit group",
    }
    sizes = [f"{stats[k]} {label}" for k, label in fields.items() if k in stats]
    return ["  Suite output  " + " · ".join(sizes)]
