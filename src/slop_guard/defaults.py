"""Default policy constants and allowed configuration schema keys for slop-guard."""

from __future__ import annotations

PYTHON_LOCKS = ("uv.lock", "poetry.lock")

PYTHON_TOOL_CONFIGS = {
    "ruff": (".ruff.toml", "ruff.toml", ".ruffignore"),
    "isort": (".isort.cfg",),
    "flake8": (".flake8",),
    "mypy": ("mypy.ini", ".mypy.ini"),
    "pyright": ("pyrightconfig.json",),
    "ty": ("ty.toml", ".ty.toml"),
}
ROOT_TOOL_CONFIGS = frozenset(path for paths in PYTHON_TOOL_CONFIGS.values() for path in paths)

TOOL_CONFIG_FILENAMES: frozenset[str] = frozenset(
    {
        *ROOT_TOOL_CONFIGS,
        ".coveragerc",
        ".bandit",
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
        ".pre-commit-config.yml",
        ".pre-commit-config.yaml",
        ".pytest.ini",
        ".pytest.toml",
        "pytest.toml",
        ".rumdl.toml",
        "pyproject.toml",
        "pytest.ini",
        "rumdl.toml",
        "setup.cfg",
        "sgconfig.yaml",
        "sgconfig.yml",
        "slop-guard.toml",
        "tach.toml",
        "tox.ini",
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
    "scripts/check.py",
    "scripts/check.sh",
    "slop-guard.toml",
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

REMOVED_RULES: frozenset[str] = frozenset({"shim-budget-exceeded"})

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
