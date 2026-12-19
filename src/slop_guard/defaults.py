"""Default policy constants and allowed configuration schema keys for slop-guard."""

from __future__ import annotations

APPROVAL_FILENAME = "slop-guard.approval"
_ASCII_PRINTABLE_MIN = 0x20
_ASCII_DEL = 0x7F


def has_control_char(value: str) -> bool:
    """Return True when value contains an ASCII control character (U+0000..U+001F or U+007F)."""
    return any(ord(ch) < _ASCII_PRINTABLE_MIN or ord(ch) == _ASCII_DEL for ch in value)


def validate_protected_path(path: str) -> None:
    """Reject protected paths containing ASCII control characters."""
    if has_control_char(path):
        msg = f"Protected path cannot contain ASCII control characters: {path!r}"
        raise ValueError(msg)


TOOL_CONFIG_FILENAMES: frozenset[str] = frozenset(
    {
        ".coveragerc",
        ".bandit",
        ".isort.cfg",
        ".markdownlintignore",
        ".pylintrc",
        ".rumdlignore",
        ".prek.toml",
        "prek.toml",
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

DEFAULT_ALLOWED_PYTEST_HOOKS = (
    "pytest_addoption",
    "pytest_report_header",
    "pytest_assertrepr_compare",
    "pytest_make_parametrize_id",
    "pytest_terminal_summary",
)

DEFAULT_ALLOWED_TOOL_CONFIGS: tuple[str, ...] = (
    ".pre-commit-config.yaml",
    "pyproject.toml",
    "sgconfig.yml",
    "slop-guard.toml",
    "tach.toml",
    "waivers.toml",
)

GLOBAL_EXCLUDED_SEGMENTS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".mypy_cache",
        ".nox",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "node_modules",
        "venv",
    }
)

DEFAULT_EXCLUDE_PATHS: tuple[str, ...] = (
    ".git",
    ".hg",
    ".mypy_cache",
    ".nox",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "artifacts",
    "build",
    "dist",
    "migrations",
    "mutants",
    "node_modules",
    "target",
    "venv",
)

DEFAULT_PROTECTED_PATHS: tuple[str, ...] = (
    ".github",
    ".pre-commit-config.yaml",
    "pyproject.toml",
    "scripts/check.py",
    "scripts/check.sh",
    "sgconfig.yml",
    "slop-guard.toml",
    "tach.toml",
    "uv.lock",
    "waivers.toml",
)

DEFAULT_DOMAIN_ALLOWED_IMPORTS: tuple[str, ...] = (
    "__future__",
    "collections",
    "dataclasses",
    "datetime",
    "decimal",
    "enum",
    "fractions",
    "functools",
    "itertools",
    "math",
    "operator",
    "pydantic",
    "re",
    "types",
    "typing",
    "uuid",
)

ALLOWED_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "allowed_tool_configs",
        "allowed_pytest_hooks",
        "bootstrap_paths",
        "clone_window_lines",
        "disabled_rules",
        "verification",
        "domain_allowed_imports",
        "domain_paths",
        "exclude_paths",
        "forbidden_lazy_modules",
        "guardrails_test_exempt_paths",
        "max_file_loc",
        "max_function_loc",
        "max_nesting_depth",
        "max_public_methods",
        "max_shim_files",
        "max_test_file_loc",
        "min_clone_line_length",
        "protected_paths",
        "required_version",
        "shim_paths",
        "source_roots",
        "test_roots",
    }
)
