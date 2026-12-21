"""Environment and configuration health inspection for `slop-guard doctor`."""

from __future__ import annotations

import platform
import shutil
from dataclasses import dataclass
from pathlib import Path

from slop_guard.config import REMOVED_RULES, SlopGuardConfig, load_config
from slop_guard.git import is_git_repo

TOOL_CANDIDATES: tuple[str, ...] = (
    "uv",
    "ruff",
    "black",
    "flake8",
    "isort",
    "mypy",
    "pyright",
    "ty",
    "tach",
    "ast-grep",
    "rumdl",
    "vulture",
    "pytest",
    "tmux",
    "chromium",
    "chromium-browser",
    "git",
)


@dataclass(frozen=True, slots=True)
class DoctorReport:
    """Structured diagnostic report for a target repository environment."""

    python_version: str
    repo_root: str
    is_git_repo: bool
    source_roots: tuple[str, ...]
    test_roots: tuple[str, ...]
    optional_roles: dict[str, tuple[str, ...]]
    nested_projects: tuple[str, ...]
    warnings: tuple[str, ...]
    waiver_count: int
    available_tools: dict[str, str | None]

    def to_dict(self) -> dict[str, object]:
        """Serialize doctor diagnostics to JSON-friendly dict."""
        return {
            "python_version": self.python_version,
            "repo_root": self.repo_root,
            "is_git_repo": self.is_git_repo,
            "source_roots": list(self.source_roots),
            "test_roots": list(self.test_roots),
            "optional_roles": {k: list(v) for k, v in self.optional_roles.items()},
            "nested_projects": list(self.nested_projects),
            "warnings": list(self.warnings),
            "waiver_count": self.waiver_count,
            "available_tools": self.available_tools,
        }


def uncovered_roots(config: SlopGuardConfig) -> list[str]:
    """List source roots that verification areas only partly classify."""
    prefixes = {path for area in config.verification.areas for path in area.paths}
    if not config.verification.areas:
        return []
    return [
        root
        for root in config.source_roots
        if not any(p in {".", root} or root.startswith(p + "/") for p in prefixes)
    ]


def run_doctor(root: Path, config: SlopGuardConfig | None = None) -> DoctorReport:
    """Inspect active interpreter, git status, resolved config roles, and local tools."""
    resolved = load_config(root) if config is None else config
    tools = {name: shutil.which(name) for name in TOOL_CANDIDATES}
    warnings = [
        f"Missing configured root: {p}"
        for p in (*resolved.source_roots, *resolved.test_roots)
        if not (root / p).is_dir() and not (p in resolved.source_roots and (root / p).is_file())
    ]
    warnings.extend(
        f"Review {p}/pyproject.toml before adding it to allowed_tool_configs."
        for p in resolved.nested_projects
        if f"{p}/pyproject.toml" not in resolved.allowed_tool_configs
    )
    if not resolved.source_roots:
        warnings.append("No source roots detected. Set source_roots explicitly.")
    warnings.extend(
        f"No verification area covers all of source root {p}. Unmapped new files will fail "
        "plan/verify until added to an area (or a baseline area)."
        for p in uncovered_roots(resolved)
    )
    warnings.extend(
        f"Removed rule {rule!r} in disabled_rules; remove this entry. "
        "Shim retirement checks still apply."
        for rule in sorted(set(resolved.disabled_rules) & REMOVED_RULES)
    )
    return DoctorReport(
        nested_projects=resolved.nested_projects,
        warnings=tuple(warnings),
        python_version=platform.python_version(),
        repo_root=str(root.resolve()),
        is_git_repo=is_git_repo(root),
        source_roots=resolved.source_roots,
        test_roots=resolved.test_roots,
        optional_roles={
            "domain_paths": resolved.domain_paths,
            "shim_paths": resolved.shim_paths,
            "bootstrap_paths": resolved.bootstrap_paths,
        },
        waiver_count=len(resolved.waivers),
        available_tools=tools,
    )
