"""Shadow tool-config, embedded-git, tracked-gitignored, and protected-config checks."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding
from slop_guard.git import (
    git_diff_changed_paths,
    git_show_optional_at_commit,
    ignored_untracked_directory,
    list_tracked_gitignored_files,
)

TOOL_CONFIG_FILENAMES = frozenset(
    {
        ".coveragerc",
        ".ignore",
        ".rgignore",
        ".markdownlint.json",
        ".markdownlint.jsonc",
        ".markdownlint.yaml",
        ".markdownlint.yml",
        ".markdownlintrc",
        ".flake8",
        ".pre-commit-config.yml",
        "pyrightconfig.json",
        ".mypy.ini",
        ".pre-commit-config.yaml",
        ".pytest.ini",
        ".pytest.toml",
        "pytest.toml",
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


_PROTECTED_FILES = TOOL_CONFIG_FILENAMES | {"uv.lock", ".python-version", "conftest.py"}


@dataclass(slots=True)
class _TrustWalk:
    root: Path
    allowed: set[str]
    findings: list[Finding] = field(default_factory=list)
    conftests: list[Path] = field(default_factory=list)


def _check_entry(state: _TrustWalk, entry: os.DirEntry[str], child_rel: str) -> None:
    if entry.is_symlink() and (entry.name in _PROTECTED_FILES or entry.is_dir()):
        state.findings.append(
            Finding(
                rule="escaping-symlink",
                path=child_rel,
                line=1,
                blocking=True,
                message=f"Replace linked directory or protected file {child_rel!r}.",
            )
        )
    if entry.name in TOOL_CONFIG_FILENAMES and child_rel not in state.allowed:
        state.findings.append(
            Finding(
                rule="no-shadow-tool-config",
                path=child_rel,
                line=1,
                fingerprint=child_rel,
                blocking=True,
                message=(
                    f"Unapproved tool configuration {child_rel!r}. Remove it or have owners "
                    "review this exact path in allowed_tool_configs."
                ),
            )
        )
    if entry.name == "conftest.py" and entry.is_file(follow_symlinks=False):
        state.conftests.append(Path(entry.path))


def _walk_configs_in_dir(state: _TrustWalk, rel_dir: str) -> None:
    abs_dir = state.root / rel_dir
    if rel_dir and (
        _is_embedded_git_dir(abs_dir)
        or (abs_dir / ".git").exists()
        or (abs_dir / ".git").is_symlink()
    ):
        state.findings.append(
            Finding(
                rule="no-embedded-git-repo",
                path=rel_dir,
                line=1,
                blocking=True,
                message=f"Remove embedded git metadata from {rel_dir!r}.",
            )
        )
        return

    with os.scandir(abs_dir) as stream:
        entries = sorted(stream, key=lambda e: e.name)

    for entry in entries:
        child_rel = entry.name if not rel_dir else f"{rel_dir}/{entry.name}"
        if child_rel == ".git":
            continue
        if entry.is_dir(follow_symlinks=False):
            if entry.name in {".venv", "venv", "node_modules"} and ignored_untracked_directory(
                state.root, child_rel
            ):
                continue
            _walk_configs_in_dir(state, child_rel)
        else:
            _check_entry(state, entry, child_rel)


def check_shadow_configs(root: Path, config: SlopGuardConfig) -> tuple[list[Finding], list[Path]]:
    """Check the trust boundary and collect all pytest hooks, even outside test roots."""
    state = _TrustWalk(root, set(config.allowed_tool_configs))
    _walk_configs_in_dir(state, "")
    return state.findings, state.conftests


def check_tracked_gitignored_files(root: Path) -> list[Finding]:
    """Flag git-tracked files matched by .gitignore that linters may silently skip."""
    return [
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
        for rel in list_tracked_gitignored_files(root)
    ]


def _is_protected(rel: str, config: SlopGuardConfig) -> bool:
    return (
        Path(rel).name in _PROTECTED_FILES
        or rel in config.allowed_tool_configs
        or _matches_prefix(rel, config.protected_paths)
    )


def _policy_table(text: str | None) -> object:
    tool = tomllib.loads(text or "").get("tool")
    return tool.get("slop-guard") if isinstance(tool, dict) else None


def _policy_changes(root: Path, base_sha: str) -> set[str]:
    changed = set()
    for name in ("slop-guard.toml", "waivers.toml", "pyproject.toml"):
        base = git_show_optional_at_commit(root, base_sha, name)
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            changed.add(name)
            continue
        try:
            head = path.read_bytes().decode() if path.is_file() else None
            if name == "pyproject.toml":
                if _policy_table(base) != _policy_table(head):
                    changed.add(name)
            elif base != head:
                changed.add(name)
        except ValueError:
            changed.add(name)
    return changed


def check_protected_config_changes(
    root: Path,
    base_sha: str,
    config: SlopGuardConfig,
    *,
    extended: bool,
) -> list[Finding]:
    """Guard policy itself, optionally also the wider rubric."""
    policy = _policy_changes(root, base_sha)
    changed = policy.copy()
    if extended:
        scoped, repo_wide = git_diff_changed_paths(root, base_sha)
        changed.update(p for p in scoped if _is_protected(p, config))
        changed.update(p for p in repo_wide if _matches_prefix(p, config.protected_paths))
    adoption = (
        "The base has no slop-guard policy. This looks like first adoption. "
        "An owner should review the policy file and re-run with --allow-config-changes."
    )
    return [
        Finding(
            rule="protected-config-modified",
            path=rel,
            line=1,
            fingerprint=rel,
            blocking=True,
            message=(
                adoption
                if rel in policy and config.policy_path is None and (root / rel).is_file()
                else f"Protected path {rel!r} changed. Revert or obtain owner approval "
                "with --allow-config-changes."
            ),
        )
        for rel in sorted(changed)
    ]
