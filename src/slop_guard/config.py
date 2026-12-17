"""Configuration and waiver loading for slop-guard (including immutable --policy-ref reads)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from slop_guard.defaults import (
    ALLOWED_CONFIG_KEYS,
    DEFAULT_ALLOWED_TOOL_CONFIGS,
    DEFAULT_DOMAIN_ALLOWED_IMPORTS,
    DEFAULT_EXCLUDE_PATHS,
    DEFAULT_PROTECTED_PATHS,
    GLOBAL_EXCLUDED_SEGMENTS,
)
from slop_guard.discovery import (
    detect_source_roots,
    detect_source_roots_from_tree,
    norm_rel,
    workspace_member_dirs,
    workspace_member_dirs_from_tree,
)
from slop_guard.git import git_show_optional_at_commit, list_git_tree_files, rev_parse_commit

__all__ = [
    "DEFAULT_ALLOWED_TOOL_CONFIGS",
    "DEFAULT_DOMAIN_ALLOWED_IMPORTS",
    "DEFAULT_EXCLUDE_PATHS",
    "DEFAULT_PROTECTED_PATHS",
    "GLOBAL_EXCLUDED_SEGMENTS",
    "ParseContext",
    "SlopGuardConfig",
    "Waiver",
    "detect_source_roots",
    "is_path_excluded",
    "load_config",
    "parse_config_text",
]


@dataclass(frozen=True, slots=True)
class Waiver:
    """Human-approved, time-bounded exception for a specific rule and path."""

    rule: str
    path: str
    reason: str
    expires: date


@dataclass(frozen=True, slots=True)
class ParseContext:
    """Optional repository context for deriving defaults while parsing policy text."""

    repo_root: Path | None = None
    tree_files: tuple[str, ...] | None = None
    policy_sha: str | None = None


@dataclass(frozen=True, slots=True)
class SlopGuardConfig:
    """Validated per-repository guardrail policy."""

    source_roots: tuple[str, ...] = ()
    test_roots: tuple[str, ...] = ("tests",)
    domain_paths: tuple[str, ...] = ()
    shim_paths: tuple[str, ...] = ()
    bootstrap_paths: tuple[str, ...] = ()
    forbidden_lazy_modules: tuple[str, ...] = ()
    guardrails_test_exempt_paths: tuple[str, ...] = ()
    allowed_tool_configs: tuple[str, ...] = DEFAULT_ALLOWED_TOOL_CONFIGS
    exclude_paths: tuple[str, ...] = DEFAULT_EXCLUDE_PATHS
    protected_paths: tuple[str, ...] = DEFAULT_PROTECTED_PATHS
    domain_allowed_imports: tuple[str, ...] = DEFAULT_DOMAIN_ALLOWED_IMPORTS
    disabled_rules: tuple[str, ...] = ()
    max_file_loc: int = 350
    max_test_file_loc: int = 600
    max_function_loc: int = 60
    max_nesting_depth: int = 4
    max_public_methods: int = 12
    max_shim_files: int = 3
    clone_window_lines: int = 10
    min_clone_line_length: int = 12
    required_version: str | None = None
    waivers: tuple[Waiver, ...] = ()
    policy_sha: str | None = None


def is_path_excluded(rel_path: str, exclude_paths: tuple[str, ...]) -> bool:
    """Return True when rel_path matches a root-anchored exclude or ignored segment."""
    norm = norm_rel(rel_path)
    if not norm:
        return False
    for prefix in exclude_paths:
        clean = norm_rel(prefix)
        if clean and (norm == clean or norm.startswith(f"{clean}/")):
            return True
    return any(part in GLOBAL_EXCLUDED_SEGMENTS for part in norm.split("/"))


def _as_str_tuple(raw: object, default: tuple[str, ...]) -> tuple[str, ...]:
    if raw is None:
        return default
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        msg = f"Expected list of strings in slop-guard config, got {type(raw).__name__}"
        raise TypeError(msg)
    return tuple(norm_rel(item) for item in raw if item.strip())


def _as_int(raw: object, default: int, field_name: str) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        msg = f"slop-guard.{field_name} must be a positive integer"
        raise ValueError(msg)
    return raw


def _parse_waivers(raw_toml: str) -> tuple[Waiver, ...]:
    data = tomllib.loads(raw_toml)
    entries = data.get("waiver", [])
    if not isinstance(entries, list):
        msg = "waivers.toml `waiver` must be an array of tables ([[waiver]])"
        raise TypeError(msg)
    waivers: list[Waiver] = []
    for item in entries:
        if not isinstance(item, dict):
            msg = "Each [[waiver]] entry must be a TOML table"
            raise TypeError(msg)
        rule = str(item.get("rule", "")).strip()
        path = norm_rel(str(item.get("path", "")))
        reason = str(item.get("reason", "")).strip()
        raw_expires = str(item.get("expires", "")).strip()
        if not rule or not path or not reason or not raw_expires:
            msg = f"Waiver entry missing required fields (rule/path/reason/expires): {item}"
            raise ValueError(msg)
        waivers.append(
            Waiver(
                rule=rule,
                path=path,
                reason=reason,
                expires=date.fromisoformat(raw_expires),
            )
        )
    return tuple(waivers)


def _extract_policy_section(
    parsed_pyproject: dict[str, object],
    parsed_slop_guard_toml: dict[str, object],
) -> dict[str, object]:
    py_section = parsed_slop_guard_toml.get("python")
    if isinstance(py_section, dict):
        return py_section
    tool = parsed_pyproject.get("tool", {})
    if isinstance(tool, dict):
        sg = tool.get("slop-guard", {})
        if isinstance(sg, dict):
            return sg
    return {}


def _validate_section_keys(section: dict[str, object]) -> None:
    unknown = sorted(key for key in section if key not in ALLOWED_CONFIG_KEYS)
    if unknown:
        msg = f"Unknown slop-guard config key(s): {', '.join(unknown)}"
        raise ValueError(msg)


def _workspace_allowed_configs(
    ctx: ParseContext,
    parsed_pyproject: dict[str, object],
) -> tuple[str, ...]:
    if ctx.tree_files is not None:
        members = workspace_member_dirs_from_tree(ctx.tree_files, parsed_pyproject)
    elif ctx.repo_root is not None:
        members = workspace_member_dirs(ctx.repo_root, parsed_pyproject)
    else:
        members = []
    extra = [f"{member}/pyproject.toml" for member in members]
    return (*DEFAULT_ALLOWED_TOOL_CONFIGS, *extra)


def _resolve_source_roots(
    section: dict[str, object],
    ctx: ParseContext,
    exclude_paths: tuple[str, ...],
    parsed_pyproject: dict[str, object],
) -> tuple[str, ...]:
    raw_src = section.get("source_roots")
    if raw_src is not None:
        return _as_str_tuple(raw_src, ())
    if ctx.tree_files is not None:
        return detect_source_roots_from_tree(ctx.tree_files, exclude_paths, parsed_pyproject)
    if ctx.repo_root is None:
        return ("src",)
    return detect_source_roots(ctx.repo_root, exclude_paths, parsed_pyproject=parsed_pyproject)


def _parse_required_version(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        msg = "slop-guard.required_version must be a string"
        raise TypeError(msg)
    return raw.strip() or None


def parse_config_text(
    pyproject_text: str | None,
    *,
    slop_guard_toml_text: str | None = None,
    waivers_text: str | None = None,
    context: ParseContext | None = None,
) -> SlopGuardConfig:
    """Parse `slop-guard.toml` `[python]` or `[tool.slop-guard]` and optional `waivers.toml`."""
    ctx = ParseContext() if context is None else context
    parsed_pyproject: dict[str, object] = (
        tomllib.loads(pyproject_text) if pyproject_text is not None else {}
    )
    parsed_sg: dict[str, object] = (
        tomllib.loads(slop_guard_toml_text) if slop_guard_toml_text is not None else {}
    )
    section = _extract_policy_section(parsed_pyproject, parsed_sg)
    _validate_section_keys(section)
    exclude_paths = _as_str_tuple(section.get("exclude_paths"), DEFAULT_EXCLUDE_PATHS)
    source_roots = _resolve_source_roots(section, ctx, exclude_paths, parsed_pyproject)
    default_configs = _workspace_allowed_configs(ctx, parsed_pyproject)
    return SlopGuardConfig(
        source_roots=source_roots,
        test_roots=_as_str_tuple(section.get("test_roots"), ("tests",)),
        domain_paths=_as_str_tuple(section.get("domain_paths"), ()),
        shim_paths=_as_str_tuple(section.get("shim_paths"), ()),
        bootstrap_paths=_as_str_tuple(section.get("bootstrap_paths"), ()),
        forbidden_lazy_modules=_as_str_tuple(section.get("forbidden_lazy_modules"), ()),
        guardrails_test_exempt_paths=_as_str_tuple(
            section.get("guardrails_test_exempt_paths"),
            (),
        ),
        allowed_tool_configs=_as_str_tuple(section.get("allowed_tool_configs"), default_configs),
        exclude_paths=exclude_paths,
        protected_paths=_as_str_tuple(section.get("protected_paths"), DEFAULT_PROTECTED_PATHS),
        domain_allowed_imports=_as_str_tuple(
            section.get("domain_allowed_imports"),
            DEFAULT_DOMAIN_ALLOWED_IMPORTS,
        ),
        disabled_rules=_as_str_tuple(section.get("disabled_rules"), ()),
        max_file_loc=_as_int(section.get("max_file_loc"), 350, "max_file_loc"),
        max_test_file_loc=_as_int(section.get("max_test_file_loc"), 600, "max_test_file_loc"),
        max_function_loc=_as_int(section.get("max_function_loc"), 60, "max_function_loc"),
        max_nesting_depth=_as_int(section.get("max_nesting_depth"), 4, "max_nesting_depth"),
        max_public_methods=_as_int(section.get("max_public_methods"), 12, "max_public_methods"),
        max_shim_files=_as_int(section.get("max_shim_files"), 3, "max_shim_files"),
        clone_window_lines=_as_int(section.get("clone_window_lines"), 10, "clone_window_lines"),
        min_clone_line_length=_as_int(
            section.get("min_clone_line_length"),
            12,
            "min_clone_line_length",
        ),
        required_version=_parse_required_version(section.get("required_version")),
        waivers=_parse_waivers(waivers_text) if waivers_text is not None else (),
        policy_sha=ctx.policy_sha,
    )


def load_config(root: Path, *, policy_ref: str | None = None) -> SlopGuardConfig:
    """Load policy from disk or from an immutable git ref without reading PR-head state."""
    if policy_ref is not None:
        policy_sha = rev_parse_commit(root, policy_ref)
        sg_text = git_show_optional_at_commit(root, policy_sha, "slop-guard.toml")
        pyproject_text = git_show_optional_at_commit(root, policy_sha, "pyproject.toml")
        waivers_text = git_show_optional_at_commit(root, policy_sha, "waivers.toml")
        tree_files = list_git_tree_files(root, policy_sha)
        return parse_config_text(
            pyproject_text,
            slop_guard_toml_text=sg_text,
            waivers_text=waivers_text,
            context=ParseContext(tree_files=tree_files, policy_sha=policy_sha),
        )

    sg_path = root / "slop-guard.toml"
    sg_text = sg_path.read_text(encoding="utf-8") if sg_path.is_file() else None
    pyproject_path = root / "pyproject.toml"
    pyproject_text = (
        pyproject_path.read_text(encoding="utf-8") if pyproject_path.is_file() else None
    )
    waivers_path = root / "waivers.toml"
    waivers_text = waivers_path.read_text(encoding="utf-8") if waivers_path.is_file() else None
    return parse_config_text(
        pyproject_text,
        slop_guard_toml_text=sg_text,
        waivers_text=waivers_text,
        context=ParseContext(repo_root=root),
    )
