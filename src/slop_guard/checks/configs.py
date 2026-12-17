"""Shadow tool-config, embedded-git, tracked-gitignored, and protected-config checks."""

from __future__ import annotations

import os
from pathlib import Path

from slop_guard.config import SlopGuardConfig, is_path_excluded
from slop_guard.findings import Finding
from slop_guard.git import git_diff_changed_paths, list_tracked_gitignored_files

TOOL_CONFIG_FILENAMES = frozenset(
    {
        ".coveragerc",
        ".mypy.ini",
        ".pre-commit-config.yaml",
        ".pytest.ini",
        ".ruff.toml",
        ".ruffignore",
        ".rumdl.toml",
        ".ty.toml",
        "mypy.ini",
        "pyproject.toml",
        "pytest.ini",
        "ruff.toml",
        "rumdl.toml",
        "setup.cfg",
        "sgconfig.yaml",
        "sgconfig.yml",
        "slop-guard.toml",
        "tach.toml",
        "tox.ini",
        "ty.toml",
        "uv.toml",
        "waivers.toml",
    }
)


def _is_embedded_git_dir(abs_dir: Path) -> bool:
    try:
        return (
            (abs_dir / "HEAD").is_file()
            and not (abs_dir / "HEAD").is_symlink()
            and (abs_dir / "config").is_file()
            and not (abs_dir / "config").is_symlink()
            and (abs_dir / "objects").is_dir()
            and not (abs_dir / "objects").is_symlink()
            and (abs_dir / "refs").is_dir()
            and not (abs_dir / "refs").is_symlink()
        )
    except OSError:
        return False


def _matches_prefix(rel_path: str, prefixes: tuple[str, ...]) -> bool:
    norm = rel_path.strip().replace("\\", "/").strip("/")
    for prefix in prefixes:
        clean = prefix.strip().replace("\\", "/").strip("/")
        if clean and (norm == clean or norm.startswith(f"{clean}/")):
            return True
    return False


def _walk_configs_in_dir(
    root: Path,
    rel_dir: str,
    config: SlopGuardConfig,
    allowed: set[str],
    findings: list[Finding],
) -> None:
    abs_dir = root if not rel_dir else root / rel_dir
    if rel_dir and _is_embedded_git_dir(abs_dir):
        findings.append(
            Finding(
                rule="no-embedded-git-repo",
                path=rel_dir,
                line=1,
                fingerprint=rel_dir,
                blocking=True,
                message=(
                    f"Embedded git repository detected at {rel_dir!r}. "
                    "Remove nested git metadata from the workspace."
                ),
            )
        )
        return

    try:
        entries = sorted(os.scandir(abs_dir), key=lambda e: e.name)
    except OSError:
        return

    for entry in entries:
        child_rel = entry.name if not rel_dir else f"{rel_dir}/{entry.name}"
        if is_path_excluded(child_rel, config.exclude_paths):
            continue
        is_link = entry.is_symlink()
        if not is_link and entry.is_dir(follow_symlinks=False):
            _walk_configs_in_dir(root, child_rel, config, allowed, findings)
            continue
        is_checkable = is_link or entry.is_file(follow_symlinks=False)
        if is_checkable and entry.name in TOOL_CONFIG_FILENAMES and child_rel not in allowed:
            findings.append(
                Finding(
                    rule="no-shadow-tool-config",
                    path=child_rel,
                    line=1,
                    fingerprint=child_rel,
                    blocking=True,
                    message=(
                        f"Shadow tool configuration {child_rel!r} is banned. Consolidate "
                        "settings inside allowlisted root configs."
                    ),
                )
            )


def check_shadow_configs(root: Path, config: SlopGuardConfig) -> list[Finding]:
    """Reject unallowlisted shadow tool configs (including symlinks) and embedded git repos."""
    allowed = {item.strip().replace("\\", "/").strip("/") for item in config.allowed_tool_configs}
    findings: list[Finding] = []
    _walk_configs_in_dir(root, "", config, allowed, findings)
    return findings


def check_tracked_gitignored_files(root: Path, config: SlopGuardConfig) -> list[Finding]:
    """Flag git-tracked files matched by .gitignore that linters may silently skip."""
    findings: list[Finding] = []
    for raw_path in list_tracked_gitignored_files(root):
        rel = raw_path.strip().replace("\\", "/").strip("/")
        if not rel or is_path_excluded(rel, config.exclude_paths):
            continue
        findings.append(
            Finding(
                rule="tracked-gitignored-file",
                path=rel,
                line=1,
                fingerprint=rel,
                blocking=True,
                message=(
                    f"Tracked file {rel!r} is ignored by .gitignore and can evade linters. "
                    "Unignore the file or untrack generated artifacts."
                ),
            )
        )
    return findings


def check_protected_config_changes(
    root: Path,
    base_sha: str,
    config: SlopGuardConfig,
) -> list[Finding]:
    """Flag modifications to protected rubric, lockfile, or workflow paths relative to base_sha."""
    scoped, repo_wide = git_diff_changed_paths(root, base_sha)
    findings: list[Finding] = []
    seen: set[str] = set()
    for raw_path in (*scoped, *repo_wide):
        rel = raw_path.strip().replace("\\", "/").strip("/")
        if not rel or rel in seen:
            continue
        if not _matches_prefix(rel, config.protected_paths):
            continue
        seen.add(rel)
        findings.append(
            Finding(
                rule="protected-config-modified",
                path=rel,
                line=1,
                fingerprint=rel,
                blocking=True,
                message=(
                    f"Protected rubric/config path {rel!r} modified without --allow-config-changes."
                ),
            )
        )
    return findings
