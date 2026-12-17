"""Environment and configuration health inspection for `slop-guard doctor`."""

from __future__ import annotations

import platform
import shutil
from dataclasses import dataclass
from pathlib import Path

from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.git import is_git_repo

TOOL_CANDIDATES: tuple[str, ...] = (
    "uv",
    "ruff",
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
            "waiver_count": self.waiver_count,
            "available_tools": self.available_tools,
        }


def run_doctor(root: Path, config: SlopGuardConfig | None = None) -> DoctorReport:
    """Inspect active interpreter, git status, resolved config roles, and local tools."""
    resolved = load_config(root) if config is None else config
    tools = {name: shutil.which(name) for name in TOOL_CANDIDATES}
    return DoctorReport(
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
