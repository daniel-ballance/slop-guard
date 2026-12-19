"""Owner-reviewed path rules and behavioral acceptance criteria."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Area:
    id: str
    paths: tuple[str, ...]
    needs: tuple[str, ...]
    tests: tuple[str, ...]
    checks: tuple[str, ...]
    gates: tuple[str, ...]
    regressions: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Verification:
    runner: tuple[str, ...] = ()
    areas: tuple[Area, ...] = ()
    min_tests: int = 1
    mutation_score: float = 0.8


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


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        msg = "Expected verification array of strings"
        raise TypeError(msg)
    return tuple(_text(item) for item in value)


def _area(value: object) -> Area:
    data = _table(value, {"id", "paths", "needs", "gates", "tests", "checks", "regressions"})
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
    )


def parse_verification(raw: object) -> Verification:
    data = _table(raw, {"runner", "areas", "min_tests", "mutation_score"})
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
    return Verification(_strings(data.get("runner", [])), areas, floor, score)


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
