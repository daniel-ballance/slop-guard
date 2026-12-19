"""Reuse identical source checks only inside one comparison under the same module graph."""

import ast

from packaging.version import Version

from slop_guard.checks import (
    check_bare_strings,
    check_comments,
    check_escapes_and_monkey_patches,
    check_imports_and_laziness,
    check_shim_policy,
    check_size_and_structure,
)
from slop_guard.config import SlopGuardConfig
from slop_guard.findings import Finding
from slop_guard.syntax import build_aliases, path_matches_prefix


class SourceChecks:
    def __init__(self) -> None:
        self._config: SlopGuardConfig | None = None
        self._files: dict[str, tuple[str, list[Finding]]] = {}

    def start(self, config: SlopGuardConfig) -> None:
        if self._config != config:
            self._files.clear()
            self._config = config

    def evaluate(
        self,
        rel: str,
        parsed: tuple[str, ast.Module],
        *,
        has_lock: bool,
        locked: dict[str, list[Version]],
    ) -> list[Finding]:
        config = self._config
        if config is None:
            msg = "Source checks require a resolved module graph"
            raise RuntimeError(msg)
        reusable = not path_matches_prefix(rel, config.shim_paths)
        cached = self._files.get(rel)
        if reusable and cached is not None and cached[0] == parsed[0]:
            return cached[1]
        findings = _scan_one_source_file(rel, parsed, config, has_lock=has_lock, locked=locked)
        if reusable:
            self._files[rel] = parsed[0], findings
        return findings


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
    findings.extend(
        check_comments(
            rel, text, tree, preserve_directives="no-hash-comments" in config.disabled_rules
        )
    )
    aliases = build_aliases(tree)
    findings.extend(check_escapes_and_monkey_patches(rel, tree, aliases, config))
    findings.extend(check_shim_policy(rel, tree, config, has_lock=has_lock, locked_versions=locked))
    if not rel.endswith(".py"):
        return findings
    findings.extend(check_bare_strings(rel, tree))
    findings.extend(check_size_and_structure(rel, text, tree, config))
    findings.extend(check_imports_and_laziness(rel, tree, config))
    return findings
