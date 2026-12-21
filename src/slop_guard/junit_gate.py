"""Structural JUnit XML verification gate (entity-disabled, count-reconciled)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path

from slop_guard.findings import Finding

SKIPPED_STATUSES = frozenset({"skipped", "notrun", "disabled", "ignored", "todo", "pending"})
FAILED_STATUSES = frozenset({"failed", "failure"})
ERROR_STATUSES = frozenset({"error", "errored", "cancelled", "canceled"})
FAILURE_TAGS = frozenset({"failure", "flakyfailure", "rerunfailure"})
ERROR_TAGS = frozenset({"error", "flakyerror", "rerunerror"})


@dataclass(frozen=True, slots=True)
class JUnitSummary:
    """Aggregated JUnit XML execution metrics."""

    tests: int
    skipped: int
    failures: int
    errors: int

    def to_dict(self) -> dict[str, int]:
        """Serialize metrics to a dict."""
        return {
            "tests": self.tests,
            "skipped": self.skipped,
            "executed": max(0, self.tests - self.skipped),
            "failures": self.failures,
            "errors": self.errors,
        }


@dataclass(slots=True)
class _SubtreeCounts:
    tests: int = 0
    skipped: int = 0
    failures: int = 0
    errors: int = 0

    def add(self, other: _SubtreeCounts) -> None:
        self.tests += other.tests
        self.skipped += other.skipped
        self.failures += other.failures
        self.errors += other.errors


def _local_tag(tag: str) -> str:
    if "}" in tag:
        tag = tag.rsplit("}", 1)[1]
    if ":" in tag:
        tag = tag.rsplit(":", 1)[1]
    return tag.lower()


def _junit_finding(rule: str, xml_name: str, message: str, metric: int | None = None) -> Finding:
    return Finding(
        rule=rule,
        path=xml_name,
        line=1,
        metric_value=metric,
        blocking=True,
        message=message,
    )


def classify_testcase(elem: ET.Element) -> tuple[bool, int, bool]:
    skipped = False
    failed = 0
    errored = False
    for child in elem:
        local = _local_tag(child.tag)
        if local in SKIPPED_STATUSES:
            skipped = True
        elif local in FAILURE_TAGS:
            failed += 1
        elif local in ERROR_TAGS:
            errored = True
    statuses = {elem.attrib.get(key, "").strip().lower() for key in ("status", "result", "outcome")}
    skipped |= bool(statuses & SKIPPED_STATUSES) or any(
        elem.get(attr, "0").strip().lower() not in {"0", "false"}
        for attr in ("skipped", "disabled", "todo", "pending")
    )
    failed = max(failed, int(bool(statuses & FAILED_STATUSES)))
    errored |= bool(statuses & ERROR_STATUSES)
    return skipped, failed, errored


def _tally_direct_testcases(
    suite: ET.Element,
    xml_name: str,
    findings: list[Finding],
    seen_ids: set[tuple[str, str]],
) -> _SubtreeCounts:
    counts = _SubtreeCounts()
    for child in suite:
        if _local_tag(child.tag) != "testcase":
            continue
        counts.tests += 1
        tc_name = child.attrib.get("name", "").strip()
        tc_class = child.attrib.get("classname", "").strip()
        if not tc_name:
            findings.append(
                _junit_finding(
                    "junit-inconsistent-counts",
                    xml_name,
                    "Every JUnit testcase needs a nonempty name.",
                )
            )
        else:
            identity = (tc_class, tc_name)
            if identity in seen_ids:
                findings.append(
                    _junit_finding(
                        "junit-inconsistent-counts",
                        xml_name,
                        f"Duplicate JUnit <testcase> identity {identity!r} in this report.",
                    )
                )
            seen_ids.add(identity)
        skipped, failed, errored = classify_testcase(child)
        counts.skipped += int(skipped)
        counts.failures += failed
        counts.errors += int(errored)
    return counts


def _parse_header_attr(
    elem: ET.Element,
    attr: str,
    xml_name: str,
    findings: list[Finding],
) -> int | None:
    raw = elem.attrib.get(attr)
    if raw is None:
        return None
    stripped = raw.strip()
    if stripped.isascii() and stripped.isdigit():
        return int(stripped)
    findings.append(
        _junit_finding(
            "junit-inconsistent-counts",
            xml_name,
            f"Invalid non-integer JUnit attribute {attr}={raw!r}.",
        )
    )
    return None


def _header_agrees(attr: str, declared: int, counted: int) -> bool:
    """Accept a `tests` header above the named cases, and exact outcome headers.

    pytest adds passing subtests to the suite total without writing a testcase for
    them. Floors and outcomes are judged on the testcases actually present, so a
    larger declared total buys nothing. A header with no cases at all stays a
    mismatch, as does a total below the cases present.
    """
    if attr == "tests" and counted > 0:
        return declared >= counted
    return declared == counted


def _check_declared_headers(
    elem: ET.Element,
    actual: _SubtreeCounts,
    tag_label: str,
    xml_name: str,
    findings: list[Finding],
) -> None:
    pairs = (
        ("tests", actual.tests),
        ("skipped", actual.skipped),
        ("failures", actual.failures),
        ("errors", actual.errors),
    )
    for attr, expected in pairs:
        declared = _parse_header_attr(elem, attr, xml_name, findings)
        if declared is not None and not _header_agrees(attr, declared, expected):
            findings.append(
                _junit_finding(
                    "junit-inconsistent-counts",
                    xml_name,
                    (
                        f"JUnit <{tag_label}> declared {attr}={declared} "
                        f"but subtree contains {expected}."
                    ),
                )
            )


def _evaluate_suite(
    elem: ET.Element,
    xml_name: str,
    findings: list[Finding],
    seen_ids: set[tuple[str, str]],
) -> _SubtreeCounts:
    totals = _tally_direct_testcases(elem, xml_name, findings, seen_ids)
    disabled = _parse_header_attr(elem, "disabled", xml_name, findings)
    statuses = {elem.attrib.get(key, "").strip().lower() for key in ("status", "result", "outcome")}
    totals.skipped += int(bool(statuses & SKIPPED_STATUSES))
    totals.failures += int(bool(statuses & FAILED_STATUSES))
    totals.errors += int(bool(statuses & ERROR_STATUSES))
    totals.skipped += disabled or 0
    for child in elem:
        local = _local_tag(child.tag)
        if local in SKIPPED_STATUSES:
            totals.skipped += 1
        elif local in ERROR_TAGS:
            totals.errors += 1
        elif local in FAILURE_TAGS:
            totals.failures += 1
        elif local in {"testsuite", "testsuites"}:
            totals.add(_evaluate_suite(child, xml_name, findings, seen_ids))
    _check_declared_headers(elem, totals, _local_tag(elem.tag), xml_name, findings)
    return totals


class _ReportBuilder(ET.TreeBuilder):
    def doctype(self, _name: str, _pubid: str | None, _system: str | None) -> None:
        msg = "JUnit XML must not contain a document type declaration"
        raise ET.ParseError(msg)


def parse_junit(xml_text: str) -> ET.Element:
    return ET.fromstring(xml_text, parser=ET.XMLParser(target=_ReportBuilder()))


def _load_junit_root(junit_path: Path) -> tuple[ET.Element | None, list[Finding]]:
    xml_text = junit_path.read_text(encoding="utf-8")
    try:
        root = parse_junit(xml_text)
    except ET.ParseError as exc:
        return None, [
            _junit_finding(
                "junit-malformed-xml",
                junit_path.name,
                f"Malformed JUnit XML: {exc}.",
            )
        ]
    if _local_tag(root.tag) not in {"testsuite", "testsuites"}:
        return None, [
            _junit_finding(
                "junit-malformed-xml",
                junit_path.name,
                f"Unexpected JUnit XML root element <{root.tag}>.",
            )
        ]
    return root, []


def _validate_junit_floors(
    summary: JUnitSummary,
    xml_name: str,
    min_tests: int,
    findings: list[Finding],
) -> None:
    executed = max(0, summary.tests - summary.skipped)
    if executed < min_tests:
        findings.append(
            _junit_finding(
                "junit-test-count-drop",
                xml_name,
                f"JUnit executed test count {executed} dropped below ratchet floor {min_tests}.",
                metric=executed,
            )
        )
    if summary.skipped > 0:
        findings.append(
            _junit_finding(
                "junit-skipped-tests",
                xml_name,
                f"JUnit reported {summary.skipped} skipped test(s); zero skips allowed.",
                metric=summary.skipped,
            )
        )
    if summary.failures > 0 or summary.errors > 0:
        findings.append(
            _junit_finding(
                "junit-test-failures",
                xml_name,
                f"JUnit reported failures={summary.failures}, errors={summary.errors}.",
            )
        )


def evaluate_junit_xml(
    junit_path: Path,
    *,
    min_tests: int = 1,
    names: list[str] | None = None,
) -> tuple[JUnitSummary, list[Finding]]:
    """Structurally verify JUnit XML: no DOCTYPE, matching counts, zero skips/failures, floor."""
    root, load_errors = _load_junit_root(junit_path)
    if root is None:
        return JUnitSummary(tests=0, skipped=0, failures=0, errors=0), load_errors

    findings: list[Finding] = []
    identities: set[tuple[str, str]] = set()
    totals = _evaluate_suite(root, junit_path.name, findings, identities)
    if names is not None:
        names.extend(name for _, name in identities)
    summary = JUnitSummary(
        tests=totals.tests,
        skipped=totals.skipped,
        failures=totals.failures,
        errors=totals.errors,
    )
    _validate_junit_floors(summary, junit_path.name, min_tests, findings)
    if summary.skipped or summary.failures or summary.errors:
        failed = [
            tc.get("name", "?")
            for tc in root.iter()
            if _local_tag(tc.tag) == "testcase" and any(classify_testcase(tc))
        ]
        if failed:
            findings = [
                replace(item, message=f"{item.message} Cases: {', '.join(failed[:5])}")
                for item in findings
            ]
    return summary, findings
