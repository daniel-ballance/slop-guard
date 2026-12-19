"""Domain import allowlist, dynamic import ban, lazy-registration, and test-detection checks."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding
from slop_guard.syntax import build_symbol_map, path_matches_prefix

_PYTEST_ENV_PARTS = ("PYTEST", "CURRENT", "TEST")
_PYTEST_ENV_KEY = "_".join(_PYTEST_ENV_PARTS)


@dataclass(frozen=True, slots=True)
class _ImportSite:
    rel: str
    line: int
    sym: str
    is_lazy: bool


def module_parts(rel: str, config: SlopGuardConfig) -> tuple[str, ...]:
    path = Path(rel)
    root = max(
        (Path(r) for r in config.source_roots if path.is_relative_to(r)),
        key=lambda p: len(p.parts),
        default=Path(),
    )
    base = root.parent if root == path or root.as_posix() in config.package_roots else root
    return path.relative_to(base).with_suffix("").parts


def _in_domain(module: str, config: SlopGuardConfig) -> bool:
    for domain in config.domain_paths:
        name = ".".join(module_parts(domain, config))
        if domain.endswith((".py", ".pyi")):
            if module == name.removesuffix(".__init__"):
                return True
        elif module == name or module.startswith(f"{name}."):
            return True
    return False


def _is_allowed_domain_import(
    module_name: str, config: SlopGuardConfig, names: tuple[str, ...]
) -> bool:
    top = module_name.partition(".")[0]
    if top in config.domain_allowed_imports:
        return True
    if _in_domain(module_name, config):
        return all(
            child not in config.source_modules or _in_domain(child, config)
            for child in (f"{module_name}.{name}" for name in names)
        )
    return bool(names) and all(_in_domain(f"{module_name}.{name}", config) for name in names)


def _check_single_import(
    site: _ImportSite,
    module_name: str,
    config: SlopGuardConfig,
    names: tuple[str, ...] = (),
) -> list[Finding]:
    top = module_name.split(".", maxsplit=1)[0] if module_name else ""
    in_domain = path_matches_prefix(site.rel, config.domain_paths)
    in_bootstrap = path_matches_prefix(site.rel, config.bootstrap_paths)
    in_shim = path_matches_prefix(site.rel, config.shim_paths)
    findings: list[Finding] = []

    if in_domain and not _is_allowed_domain_import(module_name, config, names):
        findings.append(
            Finding(
                rule="domain-purity",
                path=site.rel,
                line=site.line,
                symbol=site.sym,
                fingerprint=module_name,
                message=f"Domain import {module_name!r} is outside the pure domain allowlist.",
            )
        )
    if top == "importlib" and not in_bootstrap and not in_shim:
        findings.append(
            Finding(
                rule="no-dynamic-import",
                path=site.rel,
                line=site.line,
                symbol=site.sym,
                fingerprint=module_name,
                message="Importing `importlib` is banned outside configured bootstrap paths.",
            )
        )
    if site.is_lazy and module_name in set(config.forbidden_lazy_modules):
        findings.append(
            Finding(
                rule="no-lazy-registration-import",
                path=site.rel,
                line=site.line,
                symbol=site.sym,
                fingerprint=module_name,
                message=f"Do not lazy-import registration module {module_name!r}.",
            )
        )
    if top == "pytest":
        findings.append(
            Finding(
                rule="no-test-detection-in-src",
                path=site.rel,
                line=site.line,
                symbol=site.sym,
                fingerprint="pytest",
                message="Production code must not import pytest.",
            )
        )
    return findings


def _check_import_from(
    site: _ImportSite,
    node: ast.ImportFrom,
    config: SlopGuardConfig,
) -> list[Finding]:
    mod = node.module or ""
    if node.level:
        parts = module_parts(site.rel, config)[: -node.level]
        mod = ".".join((*parts, mod)).rstrip(".") if parts else "."
    findings = _check_single_import(site, mod, config, tuple(alias.name for alias in node.names))
    if not site.is_lazy or not mod:
        return findings
    forbidden = set(config.forbidden_lazy_modules)
    for alias in node.names:
        full = f"{mod}.{alias.name}"
        if full in forbidden:
            findings.append(
                Finding(
                    rule="no-lazy-registration-import",
                    path=site.rel,
                    line=site.line,
                    symbol=site.sym,
                    fingerprint=full,
                    message=f"Do not lazy-import registration module {full!r}.",
                )
            )
    return findings


def check_imports_and_laziness(
    rel: str,
    tree: ast.Module,
    config: SlopGuardConfig,
) -> list[Finding]:
    """Check domain purity allowlist, dynamic imports, PEP 810 laziness, and test detection."""
    findings: list[Finding] = []
    sym_map = build_symbol_map(tree)

    for node in ast.walk(tree):
        sym = sym_map.get(id(node), "")
        if isinstance(node, ast.Import):
            site = _ImportSite(
                rel=rel,
                line=node.lineno,
                sym=sym,
                is_lazy=bool(getattr(node, "is_lazy", False)),
            )
            for alias in node.names:
                findings.extend(_check_single_import(site, alias.name, config))
        elif isinstance(node, ast.ImportFrom):
            site = _ImportSite(
                rel=rel,
                line=node.lineno,
                sym=sym,
                is_lazy=bool(getattr(node, "is_lazy", False)),
            )
            findings.extend(_check_import_from(site, node, config))
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value == _PYTEST_ENV_KEY
        ):
            findings.append(
                Finding(
                    rule="no-test-detection-in-src",
                    path=rel,
                    line=node.lineno,
                    symbol=sym,
                    fingerprint=_PYTEST_ENV_KEY,
                    message=f"Production code must not branch on {_PYTEST_ENV_KEY}.",
                )
            )
    return findings
