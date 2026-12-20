"""Validate opt-in model conformance evidence without loading project code."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Never

from slop_guard.findings import Finding
from slop_guard.git import GitTrustError, git_show_optional_at_commit, rev_parse_commit

MANIFEST = "verification/manifest.json"
_ID = re.compile(r"[A-Za-z0-9_.:,-]+")
_FIELDS = {
    "name",
    "covered_sha256",
    "expected",
    "exercised",
    "sequences",
    "detected",
    "counterexamples",
}


def _require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _invalid_number(value: str) -> Never:
    msg = f"Expected an integer, got {value}"
    raise ValueError(msg)


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    _require(len(result) == len(pairs), "Duplicate JSON key")
    return result


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict) or not value:
        msg = f"Missing or empty {label} object"
        raise ValueError(msg)
    return value


def _ids(value: object, label: str) -> set[str]:
    if not isinstance(value, list) or not value:
        msg = f"Expected nonempty {label} array"
        raise ValueError(msg)
    for item in value:
        _require(isinstance(item, str) and _ID.fullmatch(item) is not None, f"Invalid {label} ID")
    result = set(value)
    _require(len(result) == len(value), f"Repeated {label} ID")
    return result


def _read(path: Path) -> bytes:
    _require(not path.is_symlink() and path.is_file(), f"Expected a regular file: {path}")
    return path.read_bytes()


def _input(root: Path, name: str) -> bytes:
    path = root
    for part in name.split("/"):
        _require(
            part not in {"", ".", ".."} and re.fullmatch(r"[A-Za-z0-9._-]+", part) is not None,
            f"Invalid covered path: {name!r}",
        )
        path /= part
        _require(not path.is_symlink(), f"Symlink in covered path: {name!r}")
    return _read(path)


def _document(raw: bytes, manifest_digest: str | None = None) -> dict[str, dict[str, object]]:
    parsed = json.loads(
        raw.decode(),
        object_pairs_hook=_unique,
        parse_constant=_invalid_number,
        parse_float=_invalid_number,
    )
    doc = _object(parsed, "document")
    keys = {"version", "areas"}
    if manifest_digest is not None:
        keys.add("manifest_sha256")
        _require(doc.get("manifest_sha256") == manifest_digest, "Report manifest hash mismatch")
    _require(keys == doc.keys(), "Unexpected or missing top-level fields")
    _require(type(doc["version"]) is int and doc["version"] == 1, "Expected version 1")
    areas = doc["areas"]
    if not isinstance(areas, list) or not areas:
        msg = "Missing or empty areas"
        raise ValueError(msg)
    result = {}
    for entry in areas:
        area = _object(entry, "area")
        name = area.get("name")
        if not isinstance(name, str) or not _ID.fullmatch(name) or name in result:
            msg = "Missing, invalid or duplicate area name"
            raise ValueError(msg)
        result[name] = area
    return result


def _base_floor(pinned: dict[str, object] | None) -> tuple[int, set[str]]:
    """Read what the reviewed base area required so an approved edit cannot lower it this run."""
    policy = pinned.get("conformance") if pinned is not None else None
    if not isinstance(policy, dict):
        return 0, set()
    floor, fixtures = policy.get("min_sequences"), policy.get("negative_fixtures")
    return (
        floor if type(floor) is int else 0,
        {item for item in fixtures if isinstance(item, str)}
        if isinstance(fixtures, list)
        else set(),
    )


def _validate_area(
    root: Path,
    area: dict[str, object],
    evidence: dict[str, object],
    pinned: dict[str, object] | None = None,
) -> dict[str, int]:
    _require(evidence.keys() == _FIELDS, "Unexpected or missing evidence fields")
    _require(evidence["counterexamples"] == [], "Conformance counterexamples reported")
    files = _object(area.get("covered_sha256"), "covered_sha256")
    _require(files == evidence["covered_sha256"], "Covered files disagree with manifest")
    for name, digest in files.items():
        actual = hashlib.sha256(_input(root, name)).hexdigest()
        _require(actual == digest, f"Stale conformance input: {name}")
    policy = _object(area.get("conformance"), "conformance")
    _require(
        policy.keys() == {"transitions_sha256", "min_sequences", "negative_fixtures"},
        "Invalid conformance policy",
    )
    expected = _ids(evidence["expected"], "expected")
    digest = hashlib.sha256("".join(f"{item}\n" for item in sorted(expected)).encode())
    _require(digest.hexdigest() == policy["transitions_sha256"], "Transition inventory drifted")
    _require(expected == _ids(evidence["exercised"], "exercised"), "Transition coverage mismatch")
    sequences = _ids(evidence["sequences"], "sequences")
    floor = policy["min_sequences"]
    _require(type(floor) is int and 0 < floor <= len(sequences), "Invalid or unmet sequence floor")
    fixtures = _ids(policy["negative_fixtures"], "negative_fixtures")
    detected = _ids(evidence["detected"], "detected")
    base_floor, base_fixtures = _base_floor(pinned)
    _require(
        base_floor <= len(sequences),
        f"Sequence floor of the reviewed base ({base_floor}) still applies to this change",
    )
    _require(
        base_fixtures <= detected,
        "Negative fixtures of the reviewed base still apply to this change: "
        + ", ".join(sorted(base_fixtures - detected)),
    )
    _require(fixtures <= detected <= fixtures | base_fixtures, "Negative fixture mismatch")
    return {"transitions": len(expected), "sequences": len(sequences), "detected": len(fixtures)}


def _verify(
    root: Path, report: Path, base: str | None, *, approved: bool
) -> dict[str, dict[str, int]]:
    raw = _input(root, MANIFEST)
    reviewed: dict[str, dict[str, object]] = {}
    if base is not None:
        pinned = git_show_optional_at_commit(root, rev_parse_commit(root, base), MANIFEST)
        _require(
            approved or raw.decode() == pinned, "Unapproved conformance manifest change vs --base"
        )
        if pinned is not None and raw.decode() != pinned:
            reviewed = _document(pinned.encode())
    manifest = _document(raw)
    areas = _document(_read(report), hashlib.sha256(raw).hexdigest())
    _require(manifest.keys() == areas.keys(), "Report areas disagree with manifest")
    return {
        name: _validate_area(root, area, areas[name], reviewed.get(name))
        for name, area in manifest.items()
    }


def evaluate_conformance(
    root: Path, report: Path, base: str | None = None, *, approved: bool = False
) -> tuple[dict[str, dict[str, int]], list[Finding]]:
    """Return a blocking finding for any incomplete or inconsistent evidence.

    An approved manifest edit may add requirements. For areas it keeps, the reviewed base's
    sequence floor and negative fixtures keep applying until the edit is itself the base.
    """
    try:
        return _verify(root, report, base, approved=approved), []
    except (GitTrustError, OSError, ValueError, RecursionError) as exc:
        return {}, [
            Finding(
                rule="conformance-gate-failed",
                path=str(report),
                line=1,
                message=str(exc),
                blocking=True,
            )
        ]
