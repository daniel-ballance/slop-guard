"""Modular static guardrail checks."""

from slop_guard.checks.comments import check_bare_strings, check_comments
from slop_guard.checks.configs import TrustScan, inspect_trust
from slop_guard.checks.escapes import check_escapes_and_monkey_patches
from slop_guard.checks.imports import check_imports_and_laziness
from slop_guard.checks.protected import (
    ProtectedPath,
    build_protected_findings,
    check_protected_config_changes,
    collect_protected_paths,
)
from slop_guard.checks.shims import check_shim_policy, load_locked_versions
from slop_guard.checks.structure import check_duplication, check_size_and_structure
from slop_guard.checks.test_integrity import check_test_file

__all__ = [
    "ProtectedPath",
    "TrustScan",
    "build_protected_findings",
    "check_bare_strings",
    "check_comments",
    "check_duplication",
    "check_escapes_and_monkey_patches",
    "check_imports_and_laziness",
    "check_protected_config_changes",
    "check_shim_policy",
    "check_size_and_structure",
    "check_test_file",
    "collect_protected_paths",
    "inspect_trust",
    "load_locked_versions",
]
