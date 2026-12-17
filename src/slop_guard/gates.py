"""Test integrity gates for JUnit XML and total-denominator mutmut accounting."""

from __future__ import annotations

from dataclasses import dataclass

from slop_guard.findings import Finding
from slop_guard.junit_gate import JUnitSummary, evaluate_junit_xml

__all__ = ["JUnitSummary", "MutmutSummary", "evaluate_junit_xml", "evaluate_mutmut_output"]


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
    for line in results_stdout.splitlines():
        if ": killed" in line:
            counts["killed"] += 1
        elif ": survived" in line:
            counts["survived"] += 1
        elif ": timeout" in line:
            counts["timeout"] += 1
        elif ": no tests" in line:
            counts["no_tests"] += 1
        elif ": " in line:
            counts["other"] += 1
    return counts


def evaluate_mutmut_output(
    results_stdout: str,
    *,
    min_score: float = 0.80,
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
                path="pyproject.toml",
                line=1,
                blocking=True,
                message="Mutmut executed 0 mutants — refusing false-green pass.",
            )
        ]

    findings = [
        Finding(
            rule=f"mutmut-{bad_key.replace('_', '-')}",
            path="pyproject.toml",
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
                path="pyproject.toml",
                line=1,
                blocking=True,
                message=f"Mutation score {score:.2%} is below threshold {min_score:.0%}.",
            )
        )
    return summary, findings
