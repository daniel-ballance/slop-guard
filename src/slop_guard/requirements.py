"""Owner-reviewed path rules and behavioral acceptance criteria."""

import re
from dataclasses import dataclass

_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
GENERATED_TASK_RUNNER: tuple[str, ...] = (
    "uv",
    "run",
    "--no-project",
    "--python",
    "3.12",
    "python",
    "-I",
    "verification/run-guard",
)


@dataclass(frozen=True, slots=True)
class Area:
    id: str
    paths: tuple[str, ...]
    needs: tuple[str, ...]
    tests: tuple[str, ...]
    checks: tuple[str, ...]
    gates: tuple[str, ...]
    regressions: tuple[tuple[str, str], ...]
    scenarios: tuple[str, ...] = ()
    profile_checks: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class Verification:
    runner: tuple[str, ...] = ()
    areas: tuple[Area, ...] = ()
    min_tests: int = 1
    mutation_score: float = 0.8
    profiles: tuple[tuple[str, tuple[str, ...]], ...] = ()


def known_profiles(policy: Verification) -> tuple[str, ...]:
    names = {name for name, _ in policy.profiles}
    for area in policy.areas:
        names.update(name for name, _ in area.profile_checks)
    return tuple(sorted(names))


def profile_runner(policy: Verification, profile: str) -> tuple[str, ...]:
    for name, runner in policy.profiles:
        if name == profile and runner:
            return runner
    return policy.runner


def _table(raw: object, keys: set[str] | None = None) -> dict[str, object]:
    if not isinstance(raw, dict) or (keys is not None and raw.keys() - keys):
        msg = f"Invalid verification table or unknown key in {raw!r}"
        raise ValueError(msg)
    return raw


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        msg = "Expected nonempty verification string without surrounding whitespace"
        raise ValueError(msg)
    return value


def _profile_name(value: object) -> str:
    name = _text(value)
    if ".." in name or _PROFILE_RE.fullmatch(name) is None:
        msg = f"Invalid verification profile name {value!r}"
        raise ValueError(msg)
    return name


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        msg = "Expected verification array of strings"
        raise TypeError(msg)
    return tuple(_text(item) for item in value)


def _profile_checks(value: object) -> tuple[tuple[str, tuple[str, ...]], ...]:
    entries = _table(value)
    result: list[tuple[str, tuple[str, ...]]] = []
    for key in sorted(entries):
        name = _profile_name(key)
        checks = _strings(entries[key])
        if not checks:
            msg = f"Expected nonempty verification check list for profile {name!r}"
            raise ValueError(msg)
        result.append((name, checks))
    return tuple(result)


def _profiles(value: object) -> tuple[tuple[str, tuple[str, ...]], ...]:
    entries = _table(value)
    result: list[tuple[str, tuple[str, ...]]] = []
    for key in sorted(entries):
        name = _profile_name(key)
        profile = _table(entries[key], {"runner"})
        result.append((name, _strings(profile.get("runner", []))))
    return tuple(result)


def _area(value: object) -> Area:
    data = _table(
        value,
        {
            "id",
            "paths",
            "needs",
            "gates",
            "tests",
            "checks",
            "regressions",
            "scenarios",
            "profile_checks",
        },
    )
    paths = _strings(data.get("paths", []))
    for path in paths:
        if path != "." and ("\\" in path or set(path.split("/")) & {"", "..", ".", "*"}):
            msg = f"Expected project-relative verification prefix, got {path!r}"
            raise ValueError(msg)
    gates = _strings(data.get("gates", []))
    if set(gates) - {"mutation", "branches", "conformance"}:
        msg = f"Unknown verification gate in {gates!r}"
        raise ValueError(msg)
    red = _table(data.get("regressions", {}))
    return Area(
        _text(data.get("id")),
        paths,
        _strings(data.get("needs", [])),
        _strings(data.get("tests", [])),
        _strings(data.get("checks", [])),
        gates,
        tuple((_text(k), _text(v)) for k, v in red.items()),
        _strings(data.get("scenarios", [])),
        _profile_checks(data.get("profile_checks", {})),
    )


def parse_verification(raw: object) -> Verification:
    data = _table(raw, {"runner", "areas", "min_tests", "mutation_score", "profiles"})
    floor = data.get("min_tests", 1)
    score = data.get("mutation_score", 0.8)
    if not isinstance(floor, int) or isinstance(floor, bool) or floor < 1:
        msg = "verification.min_tests must be a positive integer"
        raise ValueError(msg)
    if not isinstance(score, int | float) or isinstance(score, bool) or not 0 < score <= 1:
        msg = "verification.mutation_score must be in (0, 1]"
        raise ValueError(msg)
    rules = data.get("areas", [])
    if not isinstance(rules, list):
        msg = "verification.areas must be an array"
        raise TypeError(msg)
    areas = tuple(_area(item) for item in rules)
    names = {a.id for a in areas}
    if len(names) != len(areas) or any(set(a.needs) - names for a in areas):
        msg = "Duplicate verification area or unknown dependency"
        raise ValueError(msg)
    return Verification(
        _strings(data.get("runner", [])),
        areas,
        floor,
        score,
        _profiles(data.get("profiles", {})),
    )


def with_verification(
    section: dict[str, object], parent: dict[str, object], name: str
) -> dict[str, object]:
    """Allow rollout while the base scanner still validates the original static policy schema."""
    key = f"{name}-verification"
    if key not in parent:
        return section
    if "verification" in section:
        msg = "Duplicate verification policy."
        raise ValueError(msg)
    return {**section, "verification": parent[key]}
