"""Quarantined shim policy checks with PEP 440 lockfile retirement and review deadlines."""

from __future__ import annotations

import ast
import re
import tomllib
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from packaging.version import InvalidVersion, Version

from slop_guard.checks.imports import module_parts
from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding
from slop_guard.syntax import docstring_expr_ids, path_matches_prefix

SHIM_TAG_RE = re.compile(r"\bSHIM\((?P<pkg>[A-Za-z0-9][A-Za-z0-9._-]*)\):[ \t]*(?P<reason>.*)")
REMOVE_WHEN_RE = re.compile(
    r"\bRemove when:[ \t]*(?P<cond>.*?)(?=\bRemove when:|$)", re.IGNORECASE | re.MULTILINE
)
PLACEHOLDER_RE = re.compile(
    r"^(?:never|todo|tbd|later|eventually|someday|unknown|n/?a|none|fixme|permanent|\?+)[\s.!?]*$"
    r"|^.*>=\s*(?:x(?:\.y)?|tbd|todo|\?+)\s*$",
    re.IGNORECASE,
)
NUMERIC_THRESHOLD_RE = re.compile(
    r"^(?P<pkg>[A-Za-z0-9][A-Za-z0-9._-]*)\s*>=\s*(?P<ver>[0-9]\S*)(?:\s+.*)?$",
    re.IGNORECASE,
)
REVIEW_BY_RE = re.compile(r"^review-by:\s*(?P<iso>\d{4}-\d{2}-\d{2})\.?(?:\s+.*)?$", re.IGNORECASE)


def _normalize_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def load_locked_versions(lock_path: Path) -> tuple[bool, dict[str, list[Version]]]:
    """Parse PEP 440 package versions from uv or Poetry."""
    if lock_path.is_symlink() or not lock_path.is_file():
        return False, {}
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    versions: dict[str, list[Version]] = defaultdict(list)
    for pkg in data.get("package", []):
        if not isinstance(pkg, dict):
            msg = f"Malformed package record in {lock_path}"
            raise TypeError(msg)
        name = pkg.get("name")
        raw_version = pkg.get("version")
        if isinstance(name, str) and isinstance(raw_version, str):
            try:
                parsed = Version(raw_version)
            except InvalidVersion:
                continue
            versions[_normalize_pkg(name)].append(parsed)
    return True, dict(versions)


def _is_all_export_assign(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
        and stmt.targets[0].id == "__all__"
        and isinstance(stmt.value, (ast.Tuple, ast.List))
        and all(isinstance(v, ast.Constant) and isinstance(v.value, str) for v in stmt.value.elts)
    )


def _sibling_import(stmt: ast.stmt, package: str) -> bool:
    if isinstance(stmt, ast.ImportFrom):
        if stmt.level:
            return stmt.level == 1
        return stmt.module == package or (stmt.module or "").startswith(f"{package}.")
    return isinstance(stmt, ast.Import) and all(
        alias.name.startswith(f"{package}.") for alias in stmt.names
    )


def _check_shim_init(rel: str, tree: ast.Module, config: SlopGuardConfig) -> list[Finding]:
    package = ".".join(module_parts(rel, config)[:-1])
    doc_ids = docstring_expr_ids(tree)
    return [
        Finding(
            rule="shim-init-exports-only",
            path=rel,
            line=stmt.lineno,
            fingerprint=type(stmt).__name__,
            message=(
                "Shim initializers may only use sibling imports and unannotated `__all__`. "
                "Place shim code in a named module with SHIM(pkg): + Remove when:."
            ),
        )
        for stmt in tree.body
        if not (
            id(stmt) in doc_ids or _sibling_import(stmt, package) or _is_all_export_assign(stmt)
        )
    ]


def _check_threshold(
    rel: str,
    pkg: str,
    threshold: re.Match[str],
    *,
    has_lock: bool,
    locked_versions: dict[str, list[Version]],
) -> list[Finding]:
    cond = threshold.group(0)
    t_pkg = _normalize_pkg(threshold.group("pkg"))
    if not has_lock or t_pkg not in locked_versions:
        return [
            Finding(
                rule="shim-unknown-package",
                path=rel,
                line=1,
                fingerprint=t_pkg,
                blocking=True,
                message=f"Missing {t_pkg!r} in the lockfile. Restore it or use a dated review.",
            )
        ]
    try:
        t_ver = Version(threshold.group("ver").removesuffix("."))
    except InvalidVersion:
        return [
            Finding(
                rule="shim-invalid-threshold",
                blocking=True,
                path=rel,
                line=1,
                fingerprint=f"{pkg}:{cond}",
                message=f"SHIM({pkg}) has invalid PEP 440 version in `{cond}`.",
            )
        ]
    installed = locked_versions.get(t_pkg, [])
    if installed and min(installed) >= t_ver:
        return [
            Finding(
                rule="shim-retirement-due",
                path=rel,
                line=1,
                fingerprint=f"{t_pkg}>={t_ver}",
                blocking=True,
                message=(
                    f"SHIM({pkg}) hit retirement threshold `{cond}` in the lockfile "
                    f"(installed {min(installed)}). Audit and delete this shim."
                ),
            )
        ]
    return []


def _check_review_by(rel: str, pkg: str, cond: str, review: re.Match[str]) -> list[Finding]:
    try:
        deadline = date.fromisoformat(review.group("iso"))
    except ValueError:
        return [
            Finding(
                rule="shim-missing-remove-when",
                path=rel,
                line=1,
                fingerprint=f"{pkg}:{cond}",
                message=f"SHIM({pkg}) has invalid ISO date in `{cond}`.",
            )
        ]
    if deadline <= datetime.now(tz=UTC).date():
        return [
            Finding(
                rule="shim-retirement-due",
                path=rel,
                line=1,
                fingerprint=f"{pkg}:review-by:{deadline.isoformat()}",
                blocking=True,
                message=(
                    f"SHIM({pkg}) passed review deadline `{deadline.isoformat()}`. "
                    "Re-verify or delete this shim."
                ),
            )
        ]
    return []


def _check_remove_condition(
    rel: str,
    pkg: str,
    cond: str,
    *,
    has_lock: bool,
    locked_versions: dict[str, list[Version]],
) -> list[Finding]:
    if not cond or PLACEHOLDER_RE.fullmatch(cond):
        return [
            Finding(
                rule="shim-missing-remove-when",
                path=rel,
                line=1,
                fingerprint=f"{pkg}:missing",
                message=(
                    f"SHIM({pkg}) requires a verifiable `Remove when: <pkg> >= <ver>` "
                    "or `Remove when: review-by: YYYY-MM-DD` condition."
                ),
            )
        ]
    if threshold := NUMERIC_THRESHOLD_RE.fullmatch(cond):
        return _check_threshold(
            rel,
            pkg,
            threshold,
            has_lock=has_lock,
            locked_versions=locked_versions,
        )
    if review := REVIEW_BY_RE.fullmatch(cond):
        return _check_review_by(rel, pkg, cond, review)
    return [
        Finding(
            rule="shim-missing-remove-when",
            path=rel,
            line=1,
            fingerprint=f"{pkg}:unverifiable",
            message=(
                f"SHIM({pkg}) `Remove when:` must specify `<pkg> >= <version>` or "
                "`review-by: YYYY-MM-DD`, not unverifiable prose."
            ),
        )
    ]


def _tag_conditions(doc: str, matches: list[re.Match[str]], index: int) -> list[str]:
    start = matches[index].start() if index else 0
    end = matches[index + 1].start() if index + 1 < len(matches) else len(doc)
    return [m.group("cond").strip() for m in REMOVE_WHEN_RE.finditer(doc, start, end)] or [""]


def _checks_package(pkg: str, conditions: list[str]) -> bool:
    return any(
        (match := NUMERIC_THRESHOLD_RE.fullmatch(c)) is not None
        and _normalize_pkg(match.group("pkg")) == pkg
        for c in conditions
    )


def _validate_shim_tags(
    rel: str,
    doc: str,
    shim_matches: list[re.Match[str]],
    *,
    has_lock: bool,
    locked_versions: dict[str, list[Version]],
) -> list[Finding]:
    findings: list[Finding] = []
    for idx, match in enumerate(shim_matches):
        pkg = match.group("pkg").strip()
        norm_pkg = _normalize_pkg(pkg)
        conditions = _tag_conditions(doc, shim_matches, idx)
        if (
            has_lock
            and any(NUMERIC_THRESHOLD_RE.fullmatch(c) for c in conditions)
            and norm_pkg not in locked_versions
            and not _checks_package(norm_pkg, conditions)
        ):
            findings.append(
                Finding(
                    rule="shim-unknown-package",
                    path=rel,
                    line=1,
                    fingerprint=norm_pkg,
                    blocking=True,
                    message=f"SHIM({pkg}) references package not present in the lockfile.",
                )
            )
        reason = match.group("reason").lower().partition("remove when:")[0].strip()
        if not reason or PLACEHOLDER_RE.fullmatch(reason):
            findings.append(
                Finding(
                    rule="shim-invalid-reason",
                    path=rel,
                    line=1,
                    fingerprint=f"{pkg}:reason",
                    message=f"SHIM({pkg}) must explain a concrete upstream limitation.",
                )
            )
        for cond in conditions:
            findings.extend(
                _check_remove_condition(
                    rel, pkg, cond, has_lock=has_lock, locked_versions=locked_versions
                )
            )
    return findings


def check_shim_policy(
    rel: str,
    tree: ast.Module,
    config: SlopGuardConfig,
    *,
    has_lock: bool,
    locked_versions: dict[str, list[Version]],
) -> list[Finding]:
    """Validate shim quarantine placement, docstring metadata, and retirement triggers."""
    doc = ast.get_docstring(tree) or ""
    shim_matches = list(SHIM_TAG_RE.finditer(doc))
    in_canonical = path_matches_prefix(rel, config.shim_paths)
    if "_shims" in Path(rel).parts and not in_canonical:
        return [
            Finding(
                rule="shims-must-be-quarantined",
                path=rel,
                line=1,
                fingerprint=rel,
                message="Nested or unconfigured `_shims/` directories are banned.",
            )
        ]
    if not in_canonical:
        if not shim_matches:
            return []
        return [
            Finding(
                rule="shims-must-be-quarantined",
                path=rel,
                line=1,
                fingerprint=rel,
                message="SHIM(...) workarounds must live inside configured `shim_paths`.",
            )
        ]
    if Path(rel).name in {"__init__.py", "__init__.pyi"}:
        return _check_shim_init(rel, tree, config)
    if not shim_matches:
        return [
            Finding(
                rule="shim-missing-tag",
                path=rel,
                line=1,
                fingerprint=rel,
                message="Every shim module must declare `SHIM(<package>): <reason>`.",
            )
        ]
    return _validate_shim_tags(
        rel,
        doc,
        shim_matches,
        has_lock=has_lock,
        locked_versions=locked_versions,
    )
