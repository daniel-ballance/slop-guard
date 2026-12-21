"""Turn the capability catalogue into an ordered plan based on observable evidence."""

import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

from slop_guard.adoption import rule_review, toolchains
from slop_guard.adoption.automation import boundary_target, controls
from slop_guard.adoption.engines import Reports
from slop_guard.adoption.inventory import POLICY, WORKFLOW, Project, active_disabled_rules, table
from slop_guard.adoption.rules import challenged, required_challenges, settings_for
from slop_guard.adoption.stacks import MANAGERS, SUITES
from slop_guard.adoption.trials import untried

BLUEPRINT = tomllib.loads(Path(__file__).with_name("blueprint.toml").read_text(encoding="utf-8"))
PHASES = BLUEPRINT["phases"]
TOOLS = {
    "boundaries": {"tach", "dependency-cruiser"},
    "duplication": {"knip", "vulture"},
    "history": {"commitizen", "@commitlint/cli"},
    "examples": {"jest", *(s.package for group in SUITES.values() for s in group)},
    "properties": {"hypothesis", "fast-check"},
    "mutation": {"mutmut", "@stryker-mutator/core"},
    "browser": {"playwright", "@playwright/test"},
    "telemetry": {"opentelemetry-sdk", "@opentelemetry/sdk-node"},
    "proof": {"z3-solver"},
    "junit": {
        "@vitest/coverage-istanbul",
        *(c for group in SUITES.values() for s in group for c in s.coverage),
    },
}
FILES = {
    "instructions": {"AGENTS.md"},
    "ratchet": {POLICY, WORKFLOW},
    "ownership": {"CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS"},
    "supply": {m.lock for group in MANAGERS.values() for m in group.values()},
    "boundaries": {"tach.toml", ".dependency-cruiser.cjs"},
    "live": {"verification/feature_map.yaml", "scripts/verify_live.py", "scripts/verify-live.ts"},
    "conformance": {"verification/manifest.json"},
    "model": {"verification/tla", "verification/manifest.json"},
    "exceptions": {"waivers.toml"},
    "evidence": {WORKFLOW},
}


@dataclass(frozen=True)
class Practice:
    id: str
    phase: int
    layer: str
    tiers: list[int]
    packages: list[str]
    needs: list[str]
    action: str
    verify: str
    negative: str
    owner: str


CATALOG = [Practice(name, **item) for name, item in BLUEPRINT["capabilities"].items()]


def _configured(project: Project, engine: str) -> set[str]:
    policy = project.policy.get(engine, {})
    verification = project.verification[engine]
    result = set()
    if engine in project.policy:
        result.add("ratchet")
        if not active_disabled_rules(policy):
            result.add("shape")
    for field, practice in (
        ("domain_paths", "boundaries"),
        ("layer_rules", "boundaries"),
        ("bootstrap_paths", "composition"),
        ("react", "react"),
        ("shim_paths", "exceptions"),
    ):
        if policy.get(field):
            result.add(practice)
    if verification.runner:
        result.add("junit")
        if verification.areas:
            result.add("evidence")
        for area in verification.areas:
            result.update(area.gates)
            result.update(
                item.removeprefix("adoption.")
                for item in area.checks
                if item.startswith("adoption.")
            )
            if area.tests:
                result.add("examples")
    return result


def _observed(report: dict[str, object]) -> tuple[set[str], set[str]]:
    if report.get("ok") is not True:
        return set(), set()
    plan = table(report["plan"])
    observed = table(report.get("observed", {}))
    required = plan["checks"]
    cases = table(observed.get("checks", {})).get("cases", [])
    checks = (
        set(required) & set(cases)
        if isinstance(required, list) and isinstance(cases, list)
        else set()
    )
    passed = {item.removeprefix("adoption.") for item in checks if item.startswith("adoption.")}
    if report.get("base_sha"):
        passed.add("ratchet")
    if "junit" in observed:
        passed.add("junit")
        if plan["tests"]:
            passed.add("examples")
        if "coverage" in observed and plan.get("lines"):
            passed.add("evidence")
    if "conformance" in observed:
        passed.add("conformance")
    if observed.keys() & {"mutmut", "stryker"}:
        passed.add("mutation")
    return passed, {item.removesuffix(".negative") for item in passed if item.endswith(".negative")}


def _common(project: Project, reports: Reports) -> tuple[set[str], set[str], set[str]]:
    configured = []
    successful = []
    enforced = []
    for engine in project.engines:
        configured.append(_configured(project, engine))
        passed, negative = _observed(reports.get(engine, {}))
        successful.append(passed)
        enforced.append(passed & negative)
    if not configured:
        return set(), set(), set()
    return set.intersection(*configured), set.intersection(*successful), set.intersection(*enforced)


def _validate(project: Project) -> None:
    available = {name for item in CATALOG for name in item.packages} | {"python", "ts"}
    if extra := project.packages - available:
        msg = f"Unknown adoption packages {sorted(extra)}"
        raise ValueError(msg)
    optional = {item.id for item in CATALOG if "core" not in item.packages}
    for key, reason in project.omitted.items():
        if key not in optional or not isinstance(reason, str) or not reason.strip():
            msg = f"Expected an optional capability and a reason for {key!r}"
            raise ValueError(msg)


def _composition(project: Project, probes: dict[str, str]) -> dict[str, dict[str, str]]:
    target = boundary_target(project)
    if target is None:
        return {}
    if rule_review.reuse(settings_for(project, "python")):
        probes["composition"] = (
            f"Reused local.boundaries for {target}. Direct library imports rejected. "
            "Review wiring and runtime dependencies separately."
        )
    return {
        "composition": {
            "reuse": rule_review.BOUNDARY,
            "negative": f"local.boundaries.negative already rejects an import of {target}.",
            "verify": (
                f"Reuse the verified direct-import boundary for {target} if it matches the risk. "
                "Justify it under [python.rationale]."
            ),
        },
    }


def assess(project: Project, reports: Reports) -> list[dict[str, object]]:
    _validate(project)
    configured, successful, enforced = _common(project, reports)
    rows = []
    local = controls(project, reports)
    active = any(project.verification[eng].runner for eng in project.engines)
    missing = untried(project, reports) if active else set()
    probes = {k: v for k, v in challenged(project, reports).items() if k not in missing}
    hints = {}
    if "boundaries" in local and "composition" not in configured:
        hints = _composition(project, probes)
    local.update(probes)
    if active:
        successful -= required_challenges(project) - probes.keys()
        successful -= missing
        enforced &= successful
    for item in CATALOG:
        key = item.id
        sources = sorted(
            (FILES.get(key, set()) & project.files)
            | (TOOLS.get(key, set()) & project.tools)
            | toolchains.signals(project, key)
        )
        state = "detected" if sources else "unknown"
        if key == "inventory" and project.engines:
            state = "detected"
            sources = list(project.engines)
        if key in configured:
            state = "configured"
        if key in local:
            state = "local"
        if key in successful:
            state = "verified"
        if key in enforced:
            state = "enforced"
        applicable = bool(project.packages.intersection(item.packages))
        if key in project.omitted:
            state = "not_applicable"
        rows.append(
            {
                **asdict(item),
                **hints.get(key, {}),
                "stage": PHASES[item.phase],
                "state": state,
                "sources": sources,
                "local_control": local.get(key),
                "challenged": key in probes,
                "selected": applicable and key not in project.omitted,
                "reason": project.omitted.get(key),
            }
        )
    return rows
