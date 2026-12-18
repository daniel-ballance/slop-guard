"""Test integrity gates for JUnit XML and total-denominator mutmut accounting."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from slop_guard.findings import Finding
from slop_guard.junit_gate import JUnitSummary, evaluate_junit_xml

__all__ = [
    "GateConfig",
    "JUnitSummary",
    "MutmutSummary",
    "evaluate_junit_xml",
    "evaluate_mutmut_output",
    "run_optional_gates",
    "validate_gate_args",
]


@dataclass(frozen=True, slots=True)
class GateConfig:
    """Validated optional JUnit and mutmut gate parameters."""

    junit_reports: tuple[tuple[str, int], ...]
    mutmut_results: str | None
    mutmut_min_score: float


def _report_identity(path: str) -> tuple[int, int]:
    report = Path(path)
    if not report.is_file():
        msg = f"Expected a regular report file, got {path!r}"
        raise ValueError(msg)
    info = report.stat()
    return info.st_dev, info.st_ino


def validate_gate_args(
    junit: list[str],
    min_tests: list[int] | None,
    mutmut_results: list[str] | None,
    mutmut_min_score: list[float] | None,
) -> GateConfig:
    """Validate CLI JUnit and mutmut report arguments and floors."""
    if min_tests is not None and len(min_tests) != len(junit):
        msg = "Supply one --min-tests per --junit report, or omit all floors"
        raise ValueError(msg)
    if mutmut_min_score is not None and mutmut_results is None:
        msg = "--mutmut-min-score requires --mutmut-results"
        raise ValueError(msg)
    floors = [1] * len(junit) if min_tests is None else min_tests
    if len({_report_identity(path) for path in junit}) != len(junit):
        msg = "Repeated --junit reports must use distinct files"
        raise ValueError(msg)
    if len(mutmut_results or []) > 1 or len(mutmut_min_score or []) > 1:
        msg = "Specify only one mutmut report and threshold per check"
        raise ValueError(msg)
    score = (mutmut_min_score or [0.80])[0]
    results = (mutmut_results or [None])[0]
    if results is not None:
        _report_identity(results)
    if any(n < 1 for n in floors):
        msg = f"--min-tests must be >= 1, got {floors}"
        raise ValueError(msg)
    if math.isnan(score) or score <= 0.0 or score > 1.0:
        msg = f"--mutmut-min-score must be in (0, 1], got {score}"
        raise ValueError(msg)
    return GateConfig(
        junit_reports=tuple(zip(junit, floors, strict=True)),
        mutmut_results=results,
        mutmut_min_score=score,
    )


def run_optional_gates(
    gate_config: GateConfig,
    extra_findings: list[Finding],
) -> dict[str, object]:
    """Evaluate validated JUnit and mutmut reports and collect findings."""
    gate_payload: dict[str, object] = {}
    summaries: dict[str, object] = {}
    for path, floor in gate_config.junit_reports:
        summary, findings = evaluate_junit_xml(Path(path), min_tests=floor)
        summaries[path] = summary.to_dict()
        extra_findings.extend(findings)
    if len(summaries) == 1:
        gate_payload["junit"] = next(iter(summaries.values()))
    elif summaries:
        gate_payload["junit_reports"] = summaries

    if gate_config.mutmut_results is not None:
        raw_mutmut = Path(gate_config.mutmut_results).read_text(encoding="utf-8")
        mutmut_summary, mutmut_findings = evaluate_mutmut_output(
            raw_mutmut,
            min_score=gate_config.mutmut_min_score,
            report_name=gate_config.mutmut_results,
        )
        gate_payload["mutmut"] = mutmut_summary.to_dict()
        extra_findings.extend(mutmut_findings)
    return gate_payload


@dataclass(frozen=True, slots=True)
class MutmutSummary:
    """Aggregated mutmut results counting every mutant outcome in the denominator."""

    killed: int
    survived: int
    timeout: int
    no_tests: int
    other: int
    total: int
    score: float

    def to_dict(self) -> dict[str, int | float]:
        """Serialize mutation metrics to a dict."""
        return {
            "killed": self.killed,
            "survived": self.survived,
            "timeout": self.timeout,
            "no_tests": self.no_tests,
            "other": self.other,
            "total": self.total,
            "score": round(self.score, 3),
        }


def _parse_mutmut_counts(results_stdout: str) -> dict[str, int]:
    counts = {
        "killed": 0,
        "survived": 0,
        "timeout": 0,
        "no_tests": 0,
        "other": 0,
    }
    seen: set[str] = set()
    for raw in results_stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        mutant, _, outcome = line.partition(": ")
        mutant = mutant.strip()
        if not mutant or mutant in seen:
            counts["other"] += 1
            continue
        seen.add(mutant)
        key = "no_tests" if outcome == "no tests" else outcome
        counts[key if key in counts else "other"] += 1
    return counts


def evaluate_mutmut_output(
    results_stdout: str,
    *,
    min_score: float = 0.80,
    report_name: str = "mutmut results",
) -> tuple[MutmutSummary, list[Finding]]:
    """Parse `mutmut results --all true`, counting all outcomes in the score denominator."""
    counts = _parse_mutmut_counts(results_stdout)
    total = sum(counts.values())
    score = counts["killed"] / total if total > 0 else 0.0
    summary = MutmutSummary(
        killed=counts["killed"],
        survived=counts["survived"],
        timeout=counts["timeout"],
        no_tests=counts["no_tests"],
        other=counts["other"],
        total=total,
        score=score,
    )
    if total == 0:
        return summary, [
            Finding(
                rule="mutmut-zero-mutants",
                path=report_name,
                line=1,
                blocking=True,
                message="Mutmut executed 0 mutants — refusing false-green pass.",
            )
        ]

    findings = [
        Finding(
            rule=f"mutmut-{bad_key.replace('_', '-')}",
            path=report_name,
            line=1,
            metric_value=counts[bad_key],
            blocking=True,
            message=f"Mutmut had {counts[bad_key]} {bad_key} mutant(s) — refusing false green.",
        )
        for bad_key in ("timeout", "no_tests", "other")
        if counts[bad_key] > 0
    ]
    if score < min_score:
        findings.append(
            Finding(
                rule="mutmut-score-below-threshold",
                path=report_name,
                line=1,
                blocking=True,
                message=f"Mutation score {score:.2%} is below threshold {min_score:.2%}.",
            )
        )
    return summary, findings
