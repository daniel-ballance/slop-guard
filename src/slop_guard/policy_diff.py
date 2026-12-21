"""Semantic policy-weakening detection between a base git ref and the working tree."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.git import GitTrustError, git_show_optional_at_commit
from slop_guard.requirements import GENERATED_TASK_RUNNER, Area, Verification

_CEILING_FIELDS: tuple[str, ...] = (
    "max_file_loc",
    "max_test_file_loc",
    "max_function_loc",
    "max_nesting_depth",
    "max_public_methods",
    "clone_window_lines",
    "min_clone_line_length",
)
_EXPAND_FIELDS: tuple[str, ...] = (
    "disabled_rules",
    "exclude_paths",
    "guardrails_test_exempt_paths",
    "allowed_tool_configs",
    "allowed_pytest_hooks",
    "domain_allowed_imports",
)
_SHRINK_FIELDS: tuple[str, ...] = (
    "source_roots",
    "test_roots",
    "domain_paths",
    "shim_paths",
    "forbidden_lazy_modules",
)
_MANIFEST_PATH = "verification/manifest.json"


def _format_expanded(
    name: str, added: list[str], base: SlopGuardConfig, head: SlopGuardConfig
) -> list[str]:
    if (
        name == "allowed_tool_configs"
        and base.policy_path == "pyproject.toml"
        and head.policy_path == "slop-guard.toml"
        and "slop-guard.toml" in added
    ):
        entries = [
            (
                "allowed_tool_configs expanded: slop-guard.toml "
                "(Python policy moved from pyproject.toml)"
            )
        ]
        others = [item for item in added if item != "slop-guard.toml"]
        if others:
            entries.append(f"{name} expanded: {', '.join(others)}")
        return entries
    return [f"{name} expanded: {', '.join(added)}"]


def _diff_config_fields(base: SlopGuardConfig, head: SlopGuardConfig) -> list[str]:
    weakenings: list[str] = []
    for name in _CEILING_FIELDS:
        before = getattr(base, name)
        after = getattr(head, name)
        if after > before:
            weakenings.append(f"{name} raised {before} -> {after}")
    for name in _EXPAND_FIELDS:
        added = sorted(set(getattr(head, name)) - set(getattr(base, name)))
        if added:
            weakenings.extend(_format_expanded(name, added, base, head))
    for name in _SHRINK_FIELDS:
        removed = sorted(set(getattr(base, name)) - set(getattr(head, name)))
        if removed:
            weakenings.append(f"{name} removed: {', '.join(removed)}")
    return weakenings


def _diff_waivers(base: SlopGuardConfig, head: SlopGuardConfig) -> list[str]:
    base_by_key = {(w.rule, w.path): w.expires for w in base.waivers}
    weakenings: list[str] = []
    for waiver in head.waivers:
        key = (waiver.rule, waiver.path)
        prev = base_by_key.get(key)
        if prev is None:
            weakenings.append(
                f"waiver added: {waiver.rule} on {waiver.path} (expires {waiver.expires})"
            )
        elif waiver.expires > prev:
            weakenings.append(
                f"waiver extended: {waiver.rule} on {waiver.path} ({prev} -> {waiver.expires})"
            )
    return weakenings


def _diff_area(before: Area, after: Area) -> list[str]:
    weakenings: list[str] = []
    for attr in ("paths", "tests", "checks", "gates", "needs"):
        removed = sorted(set(getattr(before, attr)) - set(getattr(after, attr)))
        if removed:
            items = ", ".join(removed)
            weakenings.append(f"verification area {before.id!r} removed {attr}: {items}")
    after_regs = dict(after.regressions)
    for name, expected in before.regressions:
        if after_regs.get(name) != expected:
            weakenings.append(f"verification area {before.id!r} changed regression {name!r}")
    after_profiles = {name: set(checks) for name, checks in after.profile_checks}
    for name, checks in before.profile_checks:
        removed = sorted(set(checks) - after_profiles.get(name, set()))
        if removed:
            items = ", ".join(removed)
            weakenings.append(f"verification area {before.id!r} removed {name!r} checks: {items}")
    return weakenings


def _diff_verification(base: Verification, head: Verification) -> list[str]:
    weakenings: list[str] = []
    if head.min_tests < base.min_tests:
        weakenings.append(f"verification.min_tests lowered {base.min_tests} -> {head.min_tests}")
    if head.mutation_score < base.mutation_score:
        weakenings.append(
            f"verification.mutation_score lowered {base.mutation_score} -> {head.mutation_score}"
        )
    if base.runner and head.runner != base.runner:
        if not head.runner:
            weakenings.append("verification.runner removed")
        elif head.runner == GENERATED_TASK_RUNNER:
            weakenings.append(
                "verification.runner changed "
                "(target: verification/run-guard; review launcher and tasks)"
            )
        else:
            weakenings.append("verification.runner changed")
    head_areas = {area.id: area for area in head.areas}
    for area in base.areas:
        other = head_areas.get(area.id)
        if other is None:
            weakenings.append(f"verification area {area.id!r} removed")
        else:
            weakenings.extend(_diff_area(area, other))
    return weakenings


def _parse_manifest_areas(raw: str) -> dict[str, dict[str, object]]:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("areas"), list):
        return {}
    return {
        area["name"]: area
        for area in parsed["areas"]
        if isinstance(area, dict) and isinstance(area.get("name"), str)
    }


def _diff_manifest(root: Path, base_sha: str) -> list[str]:
    base_raw = git_show_optional_at_commit(root, base_sha, _MANIFEST_PATH)
    if base_raw is None:
        return []
    head_path = root / _MANIFEST_PATH
    if head_path.is_symlink() or not head_path.is_file():
        return [f"{_MANIFEST_PATH} removed"]
    try:
        base_areas = _parse_manifest_areas(base_raw)
        head_areas = _parse_manifest_areas(head_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return [f"{_MANIFEST_PATH} could not be compared"]
    weakenings: list[str] = []
    for name, before in sorted(base_areas.items()):
        after = head_areas.get(name)
        if after is None:
            weakenings.append(f"conformance manifest removed area {name!r}")
            continue
        weakenings.extend(_diff_manifest_area(name, before, after))
    return weakenings


def _diff_manifest_area(
    name: str, before: dict[str, object], after: dict[str, object]
) -> list[str]:
    weakenings: list[str] = []
    b_conf = before.get("conformance")
    a_conf = after.get("conformance")
    if not isinstance(b_conf, dict) or not isinstance(a_conf, dict):
        return weakenings
    b_min, a_min = b_conf.get("min_sequences"), a_conf.get("min_sequences")
    if isinstance(b_min, int) and isinstance(a_min, int) and a_min < b_min:
        weakenings.append(f"conformance area {name!r} lowered min_sequences {b_min} -> {a_min}")
    b_fix = b_conf.get("negative_fixtures")
    a_fix = a_conf.get("negative_fixtures")
    if isinstance(b_fix, list) and isinstance(a_fix, list):
        removed = sorted(set(b_fix) - set(a_fix))
        if removed:
            items = ", ".join(map(str, removed))
            weakenings.append(f"conformance area {name!r} removed negative_fixtures: {items}")
    return weakenings


def detect_policy_weakenings(root: Path, base_tip: str, head: SlopGuardConfig) -> tuple[str, ...]:
    """Return non-blocking descriptions of semantic guardrail weakenings relative to base_tip."""
    try:
        base = load_config(root, base_ref=base_tip)
    except (GitTrustError, OSError, RecursionError, tomllib.TOMLDecodeError, TypeError, ValueError):
        return ("Could not parse base policy for weakening comparison.",)
    weakenings: list[str] = []
    if base.policy_path is not None:
        if head.policy_path is None:
            weakenings.append(f"policy removed ({base.policy_path})")
        else:
            weakenings.extend(_diff_config_fields(base, head))
            weakenings.extend(_diff_waivers(base, head))
            weakenings.extend(_diff_verification(base.verification, head.verification))
    weakenings.extend(_diff_manifest(root, base_tip))
    return tuple(weakenings)
