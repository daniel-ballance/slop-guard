"""Repository-wide scanner orchestrating all enabled static checks."""

from __future__ import annotations

import ast
import os
import tokenize
from dataclasses import dataclass, replace
from pathlib import Path

from packaging.version import Version

from slop_guard.checks import (
    TrustScan,
    check_bare_strings,
    check_comments,
    check_duplication,
    check_escapes_and_monkey_patches,
    check_imports_and_laziness,
    check_shim_policy,
    check_size_and_structure,
    check_test_file,
    inspect_trust,
    load_locked_versions,
)
from slop_guard.checks.bindings import Bindings
from slop_guard.checks.collection import collection_controls
from slop_guard.checks.imports import module_parts
from slop_guard.checks.plugins import local_plugins, test_module_names
from slop_guard.config import SlopGuardConfig, is_path_excluded, load_config
from slop_guard.findings import Finding
from slop_guard.syntax import build_aliases, path_matches_prefix


def _symlink_finding(rel: str, detail: str) -> Finding:
    return Finding(
        rule="escaping-symlink",
        path=rel,
        line=1,
        fingerprint=rel,
        blocking=True,
        message=detail,
    )


def _has_symlink_component(root: Path, rel_path: str) -> bool:
    current = root
    for segment in rel_path.strip("/").split("/"):
        if not segment:
            continue
        current = current / segment
        if current.is_symlink():
            return True
    return False


@dataclass(slots=True)
class _WalkState:
    root: Path
    config: SlopGuardConfig
    suffixes: frozenset[str]
    files: list[Path]
    symlink_findings: list[Finding]
    skip_roots: tuple[str, ...] = ()


def _walk_python_files(rel_dir: str, state: _WalkState) -> None:
    abs_dir = state.root / rel_dir
    with os.scandir(abs_dir) as stream:
        entries = sorted(stream, key=lambda e: e.name)
    for entry in entries:
        child_rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
        if entry.is_symlink():
            state.symlink_findings.append(
                _symlink_finding(
                    child_rel,
                    f"Symlink {child_rel!r} is banned inside scanned source/test roots.",
                )
            )
            continue
        if child_rel in state.skip_roots or is_path_excluded(child_rel, state.config.exclude_paths):
            continue
        if entry.is_dir(follow_symlinks=False):
            _walk_python_files(child_rel, state)
        elif entry.is_file(follow_symlinks=False):
            path = Path(entry.path)
            if path.suffix in state.suffixes:
                state.files.append(path)


def _collect_source_files(root: Path, config: SlopGuardConfig) -> tuple[list[Finding], list[Path]]:
    if not config.source_roots:
        return [
            Finding(
                rule="missing-src-tree",
                path=".",
                line=1,
                fingerprint="no-source-roots",
                blocking=True,
                message="No source roots configured or detected (set source_roots).",
            )
        ], []

    files: list[Path] = []
    root_findings: list[Finding] = []
    walk_state = _WalkState(
        root=root,
        config=config,
        suffixes=frozenset({".py", ".pyi"}),
        files=files,
        symlink_findings=root_findings,
        skip_roots=(*config.test_roots, *(f"{p}/conftest.py" for p in config.nested_projects)),
    )
    for rel_root in config.source_roots:
        if _has_symlink_component(root, rel_root):
            root_findings.append(
                _symlink_finding(
                    rel_root,
                    f"Configured source root {rel_root!r} traverses a symlink.",
                )
            )
            continue
        target = root / rel_root
        if not target.is_dir():
            root_findings.append(
                Finding(
                    rule="missing-src-tree",
                    path=rel_root,
                    line=1,
                    fingerprint=rel_root,
                    blocking=True,
                    message=f"Configured source root {rel_root!r} does not exist.",
                )
            )
            continue
        before = len(files)
        _walk_python_files(rel_root, walk_state)
        if len(files) == before:
            root_findings.append(
                Finding(
                    rule="empty-src-tree",
                    path=rel_root,
                    line=1,
                    blocking=True,
                    message=f"Source root {rel_root!r} contains zero Python files.",
                )
            )
    return root_findings, sorted(set(files))


def _parse_python(path: Path, rel: str, findings: list[Finding]) -> tuple[str, ast.Module] | None:
    try:
        with tokenize.open(path) as stream:
            text = stream.read()
        return text, ast.parse(text, filename=rel)
    except (SyntaxError, UnicodeError) as exc:
        message = exc.msg if isinstance(exc, SyntaxError) else str(exc)
        findings.append(
            Finding(
                rule="syntax-error",
                path=rel,
                line=getattr(exc, "lineno", None) or 1,
                fingerprint=message,
                blocking=True,
                message=message,
            )
        )
        return None


def _scan_one_source_file(
    rel: str,
    parsed: tuple[str, ast.Module],
    config: SlopGuardConfig,
    *,
    has_lock: bool,
    locked: dict[str, list[Version]],
) -> list[Finding]:
    text, tree = parsed
    findings: list[Finding] = []
    findings.extend(check_comments(rel, text, tree))
    aliases = build_aliases(tree)
    findings.extend(check_escapes_and_monkey_patches(rel, tree, aliases, config))
    findings.extend(check_shim_policy(rel, tree, config, has_lock=has_lock, locked_versions=locked))
    if not rel.endswith(".py"):
        return findings
    findings.extend(check_bare_strings(rel, tree))
    findings.extend(check_size_and_structure(rel, text, tree, config))
    findings.extend(check_imports_and_laziness(rel, tree, config))
    return findings


def _test_files(
    root: Path, config: SlopGuardConfig, conftests: list[Path], findings: list[Finding]
) -> list[Path]:
    test_files = conftests.copy()
    walk_state = _WalkState(
        root=root,
        config=config,
        suffixes=frozenset({".py"}),
        files=test_files,
        symlink_findings=findings,
    )
    for rel_root in dict.fromkeys((*config.test_roots, *config.implicit_test_roots)):
        if _has_symlink_component(root, rel_root):
            findings.append(
                _symlink_finding(
                    rel_root,
                    f"Configured test root {rel_root!r} traverses a symlink.",
                )
            )
            continue
        tests_dir = root / rel_root
        before = len(test_files)
        if tests_dir.is_dir():
            _walk_python_files(rel_root, walk_state)
        if rel_root in config.existing_test_roots and len(test_files) == before:
            findings.append(
                Finding(
                    rule="missing-test-tree",
                    path=rel_root,
                    line=1,
                    blocking=True,
                    message="Restore these Python tests or review the root removal in policy.",
                )
            )

    return test_files


def _scan_tests(root: Path, config: SlopGuardConfig, conftests: list[Path]) -> list[Finding]:
    findings: list[Finding] = []
    test_files = _test_files(root, config, conftests, findings)
    plugins = local_plugins(root, test_files, config)
    config = replace(
        config,
        test_modules=test_module_names(root, test_files, config),
        plugin_files=frozenset(p.relative_to(root).as_posix() for p in plugins),
    )
    for path in sorted(set(test_files) | plugins):
        rel = path.relative_to(root).as_posix()
        if (parsed := _parse_python(path, rel, findings)) is not None:
            findings.extend(check_test_file(rel, *parsed, config, root=root))
    return findings


def existing_controls(root: Path, config: SlopGuardConfig) -> tuple[str, ...]:
    """Report existing controls for review in a newly generated policy."""
    conftests = inspect_trust(root, config).conftests
    files = _test_files(root, config, conftests, [])
    plugins = local_plugins(root, files, config)
    controls: set[str] = set()
    for path in set(files) | plugins:
        if parsed := _parse_python(path, path.relative_to(root).as_posix(), []):
            tree = parsed[1]
            controls.update(
                name
                for _, name in collection_controls(
                    tree,
                    Bindings(tree),
                    conftest=path.name == "conftest.py",
                    plugin=path in plugins,
                )
            )
    return tuple(sorted(controls.union(config.allowed_pytest_hooks))) if controls else ()


def _select_lock(root: Path, rel: str, config: SlopGuardConfig) -> Path | None:
    for parent in Path(rel).parents:
        lock = parent / "uv.lock"
        if config.lock_paths is None:
            if (root / lock).is_file():
                return root / lock
        elif lock.as_posix() in config.lock_paths:
            return root / lock
    return None


def _module_index(root: Path, resolved: SlopGuardConfig, src_files: list[Path]) -> SlopGuardConfig:
    packages = {path.parent for path in src_files if path.stem == "__init__"}
    resolved = replace(
        resolved, package_roots=tuple(r for r in resolved.source_roots if root / r in packages)
    )
    modules = (module_parts(path.relative_to(root).as_posix(), resolved) for path in src_files)
    return replace(
        resolved,
        source_modules=frozenset(
            ".".join(parts[:i]) for parts in modules for i in range(1, len(parts) + 1)
        ),
    )


def scan_repository(
    root: Path, config: SlopGuardConfig | None = None, *, trust: TrustScan | None = None
) -> list[Finding]:
    """Run all configured checks across source roots and test roots."""
    resolved = load_config(root) if config is None else config
    disabled = set(resolved.disabled_rules)

    trust = trust or inspect_trust(root, resolved)
    findings = list(trust.findings)
    conftests = trust.conftests
    root_findings, src_files = _collect_source_files(root, resolved)
    findings.extend(root_findings)

    resolved = _module_index(root, resolved, src_files)
    locks: dict[Path, tuple[bool, dict[str, list[Version]]]] = {}
    py_texts: dict[str, str] = {}
    shim_count = 0

    for path in src_files:
        rel = path.relative_to(root).as_posix()
        parsed = _parse_python(path, rel, findings)
        if parsed is None:
            continue
        in_shim = path_matches_prefix(rel, resolved.shim_paths)
        has_lock, locked = False, {}
        if in_shim and (lock := _select_lock(root, rel, resolved)) is not None:
            if lock not in locks:
                locks[lock] = load_locked_versions(lock)
            has_lock, locked = locks[lock]
        findings.extend(
            _scan_one_source_file(rel, parsed, resolved, has_lock=has_lock, locked=locked)
        )
        if path.suffix == ".py":
            py_texts[rel] = parsed[0]
        if in_shim and path.stem != "__init__":
            shim_count += 1

    if shim_count > resolved.max_shim_files:
        findings.append(
            Finding(
                rule="shim-budget-exceeded",
                path=resolved.shim_paths[0] if resolved.shim_paths else "src",
                line=1,
                metric_value=shim_count,
                message=(
                    f"Found {shim_count} shim modules (budget {resolved.max_shim_files}). "
                    "Retire existing shims before adding new ones."
                ),
            )
        )

    findings.extend(check_duplication(py_texts, resolved))
    findings.extend(_scan_tests(root, resolved, conftests))
    return [f for f in findings if f.blocking or f.rule not in disabled]
