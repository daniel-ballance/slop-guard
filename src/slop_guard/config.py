"""Configuration and waiver loading for slop-guard."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from slop_guard.controls import validate_controls
from slop_guard.defaults import (
    ALLOWED_CONFIG_KEYS,
    DEFAULT_ALLOWED_PYTEST_HOOKS,
    DEFAULT_ALLOWED_TOOL_CONFIGS,
    DEFAULT_DOMAIN_ALLOWED_IMPORTS,
    DEFAULT_EXCLUDE_PATHS,
    DEFAULT_PROTECTED_PATHS,
    GLOBAL_EXCLUDED_SEGMENTS,
)
from slop_guard.discovery import (
    Layout,
    detect_source_roots,
    discover_layout,
    disk_files,
    is_path_excluded,
    norm_rel,
    workspace_member_dirs_from_tree,
)
from slop_guard.git import git_show_optional_at_commit, list_git_tree_files, rev_parse_commit
from slop_guard.requirements import Verification, parse_verification, with_verification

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
    layout_files: tuple[str, ...] | None = None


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
    allowed_pytest_hooks: tuple[str, ...] = DEFAULT_ALLOWED_PYTEST_HOOKS
    allowed_tool_configs: tuple[str, ...] = DEFAULT_ALLOWED_TOOL_CONFIGS
    exclude_paths: tuple[str, ...] = DEFAULT_EXCLUDE_PATHS
    protected_paths: tuple[str, ...] = DEFAULT_PROTECTED_PATHS
    domain_allowed_imports: tuple[str, ...] = DEFAULT_DOMAIN_ALLOWED_IMPORTS
    disabled_rules: tuple[str, ...] = ()
    verification: Verification = field(default_factory=Verification)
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
    policy_path: str | None = None
    lock_paths: tuple[str, ...] | None = None
    nested_projects: tuple[str, ...] = ()
    package_roots: tuple[str, ...] = ()
    test_modules: frozenset[str] = frozenset()
    source_modules: frozenset[str] = frozenset()
    base_files: tuple[str, ...] | None = None
    existing_test_roots: tuple[str, ...] = ()
    implicit_test_roots: tuple[str, ...] = ()
    inferred_sources: tuple[str, ...] = ()
    implicit_sources: bool = False
    implicit_tests: bool = False
    plugin_files: frozenset[str] = frozenset()


def _loads_toml(raw: str) -> dict[str, object]:
    try:
        return tomllib.loads(raw)
    except RecursionError as exc:
        msg = "TOML input exceeds maximum nesting depth"
        raise ValueError(msg) from exc


def _as_str_tuple(
    raw: object, default: tuple[str, ...], *, normalize: bool = True
) -> tuple[str, ...]:
    if raw is None:
        return default
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        msg = f"Expected list of strings in slop-guard config, got {type(raw).__name__}"
        raise TypeError(msg)
    return tuple(norm_rel(item) for item in raw) if normalize else tuple(raw)


def _allowed_controls(raw: object) -> tuple[str, ...]:
    return validate_controls(_as_str_tuple(raw, DEFAULT_ALLOWED_PYTEST_HOOKS, normalize=False))


def _as_int(raw: object, default: int, field_name: str) -> int:
    if raw is None:
        return default
    minimum = 0 if field_name == "max_shim_files" else 1
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < minimum:
        msg = f"slop-guard.{field_name} must be an integer >= {minimum}"
        raise ValueError(msg)
    return raw


def _waiver_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        msg = "Waiver rule, path and reason must be nonempty strings"
        raise TypeError(msg)
    return value.strip()


def _parse_waivers(raw_toml: str) -> tuple[Waiver, ...]:
    data = _loads_toml(raw_toml)
    if set(data) - {"waiver"}:
        msg = "Expected only [[waiver]] tables in waivers.toml"
        raise ValueError(msg)
    entries = data.get("waiver", [])
    if not isinstance(entries, list):
        msg = "waivers.toml `waiver` must be an array of tables ([[waiver]])"
        raise TypeError(msg)
    waivers: list[Waiver] = []
    for item in entries:
        if not isinstance(item, dict):
            msg = "Each [[waiver]] entry must be a TOML table"
            raise TypeError(msg)
        if set(item) != {"rule", "path", "reason", "expires"}:
            msg = "Each waiver requires exactly rule, path, reason and expires"
            raise ValueError(msg)
        rule, path, reason = (_waiver_text(item[field]) for field in ("rule", "path", "reason"))
        raw_date = item["expires"]
        if not isinstance(raw_date, (date, str)):
            msg = "Waiver expires must be a date or an ISO date string"
            raise TypeError(msg)
        expires = date.fromisoformat(str(raw_date))
        waivers.append(Waiver(rule, norm_rel(path), reason, expires))
    return tuple(waivers)


def _extract_policy_section(
    parsed_pyproject: dict[str, object],
    parsed_slop_guard_toml: dict[str, object],
) -> tuple[str | None, dict[str, object]]:
    py_section = parsed_slop_guard_toml.get("python")
    if isinstance(py_section, dict):
        return "slop-guard.toml", with_verification(py_section, parsed_slop_guard_toml, "python")
    if "python" in parsed_slop_guard_toml:
        msg = "slop-guard.toml requires a [python] table"
        raise TypeError(msg)
    tool = parsed_pyproject.get("tool", {})
    if isinstance(tool, dict):
        sg = tool.get("slop-guard")
        if isinstance(sg, dict):
            return "pyproject.toml", with_verification(sg, tool, "slop-guard")
        if sg is not None:
            msg = "pyproject.toml requires a [tool.slop-guard] table"
            raise TypeError(msg)
    if "python-verification" in parsed_slop_guard_toml or (
        isinstance(tool, dict) and "slop-guard-verification" in tool
    ):
        msg = "Verification requires a static policy in the same file."
        raise ValueError(msg)
    return None, {}


def _validate_section_keys(section: dict[str, object]) -> None:
    unknown = sorted(key for key in section if key not in ALLOWED_CONFIG_KEYS)
    if unknown:
        msg = f"Unknown slop-guard config key(s): {', '.join(unknown)}"
        raise ValueError(msg)


def _parse_required_version(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        msg = "slop-guard.required_version must be a string"
        raise TypeError(msg)
    if not raw.strip():
        msg = "required_version cannot be empty"
        raise ValueError(msg)
    return raw.strip()


def _existing_tests(
    roots: tuple[str, ...], ctx: ParseContext, excludes: tuple[str, ...]
) -> tuple[str, ...]:
    files = [
        p for p in ctx.tree_files or () if p.endswith(".py") and not is_path_excluded(p, excludes)
    ]
    return tuple(d for d in roots if any(p.startswith(f"{d}/") for p in files))


def _layout(
    ctx: ParseContext, parsed_pyproject: dict[str, object], exclude_paths: tuple[str, ...]
) -> tuple[Layout, tuple[str, ...]]:
    files = ctx.layout_files if ctx.layout_files is not None else ctx.tree_files
    if ctx.layout_files is None and ctx.repo_root is not None:
        files = disk_files(ctx.repo_root, exclude_paths)
    members = workspace_member_dirs_from_tree(files or (), parsed_pyproject, exclude_paths)
    layout = discover_layout(files, members, exclude_paths)
    return layout, (*DEFAULT_ALLOWED_TOOL_CONFIGS, *(f"{m}/pyproject.toml" for m in members))


def _conventional_tests(layout: Layout) -> tuple[str, ...]:
    """Check new conventional suites without declaring non-Python directories as roots."""
    return ("tests", *(f"{p}/tests" for p in layout.projects))


def _test_roots(
    ctx: ParseContext, layout: Layout, section: dict[str, object], exclude_paths: tuple[str, ...]
) -> tuple[tuple[str, ...], bool]:
    test_roots = _as_str_tuple(section.get("test_roots"), layout.tests)
    implicit = ctx.tree_files is not None and "test_roots" not in section
    if implicit and ctx.repo_root is not None:
        baseline = discover_layout(ctx.tree_files, [], exclude_paths)
        test_roots = tuple(sorted(set(test_roots) | set(baseline.tests)))
    return test_roots, implicit


def parse_config_text(
    pyproject_text: str | None,
    *,
    slop_guard_toml_text: str | None = None,
    waivers_text: str | None = None,
    context: ParseContext | None = None,
) -> SlopGuardConfig:
    """Parse `slop-guard.toml` `[python]` or `[tool.slop-guard]` and optional `waivers.toml`."""
    ctx = ParseContext() if context is None else context
    parsed_pyproject = _loads_toml(pyproject_text or "")
    policy_path, section = _extract_policy_section(
        parsed_pyproject, _loads_toml(slop_guard_toml_text or "")
    )
    _validate_section_keys(section)
    exclude_paths = _as_str_tuple(section.get("exclude_paths"), DEFAULT_EXCLUDE_PATHS)
    layout, default_configs = _layout(ctx, parsed_pyproject, exclude_paths)
    test_roots, implicit = _test_roots(ctx, layout, section, exclude_paths)
    return SlopGuardConfig(
        source_roots=_as_str_tuple(section.get("source_roots"), layout.sources),
        test_roots=test_roots,
        inferred_sources=layout.sources,
        implicit_sources="source_roots" not in section,
        implicit_tests="test_roots" not in section,
        existing_test_roots=_existing_tests(test_roots, ctx, exclude_paths),
        base_files=ctx.tree_files,
        implicit_test_roots=_conventional_tests(layout) if implicit else (),
        nested_projects=layout.projects,
        lock_paths=layout.locks if context is not None else None,
        policy_path=policy_path,
        domain_paths=_as_str_tuple(section.get("domain_paths"), ()),
        shim_paths=_as_str_tuple(section.get("shim_paths"), ()),
        bootstrap_paths=_as_str_tuple(section.get("bootstrap_paths"), ()),
        forbidden_lazy_modules=_as_str_tuple(section.get("forbidden_lazy_modules"), ()),
        guardrails_test_exempt_paths=_as_str_tuple(section.get("guardrails_test_exempt_paths"), ()),
        allowed_pytest_hooks=_allowed_controls(section.get("allowed_pytest_hooks")),
        allowed_tool_configs=_as_str_tuple(section.get("allowed_tool_configs"), default_configs),
        exclude_paths=exclude_paths,
        protected_paths=_as_str_tuple(section.get("protected_paths"), DEFAULT_PROTECTED_PATHS),
        domain_allowed_imports=_as_str_tuple(
            section.get("domain_allowed_imports"),
            DEFAULT_DOMAIN_ALLOWED_IMPORTS,
        ),
        disabled_rules=_as_str_tuple(section.get("disabled_rules"), ()),
        verification=parse_verification(section.get("verification", {})),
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


def _read_policy_file(root: Path, name: str) -> str | None:
    path = root / name
    if path.is_symlink():
        msg = f"Refusing to read policy through symlink {name!r}"
        raise ValueError(msg)
    return path.read_text(encoding="utf-8") if path.is_file() else None


def load_config(
    root: Path,
    *,
    base_ref: str | None = None,
    base_files: tuple[str, ...] | None = None,
    layout_files: tuple[str, ...] | None = None,
) -> SlopGuardConfig:
    """Load policy from disk or from an immutable git ref without reading PR-head state."""
    names = ("slop-guard.toml", "pyproject.toml", "waivers.toml")
    if base_ref is not None:
        policy_sha = rev_parse_commit(root, base_ref)
        sg_text, pyproject_text, waivers_text = (
            git_show_optional_at_commit(root, policy_sha, name) for name in names
        )
        ctx = ParseContext(tree_files=list_git_tree_files(root, policy_sha), policy_sha=policy_sha)
    else:
        sg_text, pyproject_text, waivers_text = (_read_policy_file(root, name) for name in names)
        ctx = ParseContext(repo_root=root, tree_files=base_files, layout_files=layout_files)
    return parse_config_text(
        pyproject_text, slop_guard_toml_text=sg_text, waivers_text=waivers_text, context=ctx
    )
