"""Idempotent greenfield/brownfield repository initializer (never clobbers existing setups)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.scan import existing_controls

MIN_MINOR = 12
WORKFLOW_FILENAME = ".github/workflows/slop-guard.yml"
ACTION_REF = "daniel-ballance/slop-guard@7c7963d6b0a7476f79369c5b6d3826ffcd48ec43"


@dataclass(frozen=True, slots=True)
class PlannedAction:
    """Single file creation or append operation planned by `slop-guard init`."""

    rel_path: str
    kind: str
    content: str
    controls: tuple[str, ...] = ()


def _detect_roles(
    root: Path, source_roots: tuple[str, ...]
) -> tuple[list[str], list[str], list[str]]:
    domain_paths: list[str] = []
    shim_paths: list[str] = []
    bootstrap_paths: list[str] = []
    for src_root in source_roots:
        base = root / src_root
        if not base.is_dir():
            continue
        candidates = (
            [base]
            if (base / "__init__.py").is_file()
            else [
                child
                for child in sorted(base.iterdir())
                if child.is_dir() and not child.name.startswith(".")
            ]
        )
        for pkg_dir in candidates:
            if (pkg_dir / "domain").is_dir():
                domain_paths.append((pkg_dir / "domain").relative_to(root).as_posix())
            if (pkg_dir / "_shims").is_dir():
                shim_paths.append((pkg_dir / "_shims").relative_to(root).as_posix())
            if (pkg_dir / "bootstrap").is_dir():
                bootstrap_paths.append((pkg_dir / "bootstrap").relative_to(root).as_posix())
    return domain_paths, shim_paths, bootstrap_paths


def _toml_list(items: list[str] | tuple[str, ...]) -> str:
    return json.dumps(items, ensure_ascii=False)


def _render_section(
    root: Path, config: SlopGuardConfig, controls: tuple[str, ...], *, shared: bool
) -> str:
    sources = config.source_roots or ("src",)
    domain_paths, shim_paths, bootstrap_paths = _detect_roles(root, sources)
    lines = [
        "",
        "[python]" if shared else "[tool.slop-guard]",
        f"source_roots = {_toml_list(sources)}",
    ]
    if controls:
        lines.append(f"allowed_pytest_hooks = {_toml_list(controls)}")
    if config.test_roots:
        lines.append(f"test_roots = {_toml_list(config.test_roots)}")
    projects = [
        f"{m}/pyproject.toml"
        for m in config.nested_projects
        if f"{m}/src" in sources and f"{m}/pyproject.toml" not in config.allowed_tool_configs
    ]
    allowed = [
        name
        for name in config.allowed_tool_configs
        if name in {"slop-guard.toml", "waivers.toml"} or (root / name).is_file()
    ]
    lines.append(f"allowed_tool_configs = {_toml_list([*allowed, *projects])}")
    if domain_paths:
        lines.append(f"domain_paths = {_toml_list(domain_paths)}")
    if shim_paths:
        lines.append(f"shim_paths = {_toml_list(shim_paths)}")
    if bootstrap_paths:
        lines.append(f"bootstrap_paths = {_toml_list(bootstrap_paths)}")
    lines.extend(
        [
            "max_file_loc = 350",
            "max_function_loc = 60",
            "max_nesting_depth = 4",
            "max_public_methods = 12",
            "",
        ]
    )
    return "\n".join(lines)


def _workflow_python(root: Path, projects: tuple[str, ...]) -> str:
    minors = [MIN_MINOR]
    for project in (".", *projects):
        path = root / project / ".python-version"
        if path.is_symlink() or not path.is_file():
            continue
        hint = path.read_text(encoding="utf-8").strip()
        if match := re.fullmatch(r"3\.(\d{1,2})(?:\.\d+)?(?:\+gil)?", hint):
            minors.append(int(match[1]))
    return f"3.{max(minors)}"


def _render_github_workflow(python_version: str) -> str:
    ref_expr = (
        "${{ github.event.pull_request.base.sha || "
        "(!github.event.created && github.event.before) || '' }}"
    )
    protect_expr = "${{ github.event_name == 'pull_request' && 'true' || 'false' }}"
    allow_expr = "${{ github.event_name == 'push' && !github.event.created && 'true' || 'false' }}"
    return (
        "name: slop-guard\n"
        "\n"
        "on:\n"
        "  pull_request:\n"
        "    branches: [main]\n"
        "  push:\n"
        "    branches: [main]\n"
        "\n"
        "permissions:\n"
        "  contents: read\n"
        "\n"
        "jobs:\n"
        "  guardrails:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
        "        with:\n"
        "          fetch-depth: 0\n"
        "      - name: Run slop-guard differential check against base policy\n"
        f"        uses: {ACTION_REF}\n"
        "        with:\n"
        f'          python-version: "{python_version}"\n'
        f'          base-ref: "{ref_expr}"\n'
        f'          protect-configs: "{protect_expr}"\n'
        f'          allow-config-changes: "{allow_expr}"\n'
    )


def _render_codeowners_snippet() -> str:
    return (
        "# slop-guard protected rubric paths (replace @maintainers with real handles)\n"
        "pyproject.toml @maintainers\n"
        "/slop-guard.toml @maintainers\n"
        "scripts/check.sh @maintainers\n"
        "scripts/check.py @maintainers\n"
        "**/_shims/ @maintainers\n"
        "uv.lock @maintainers\n"
        ".python-version @maintainers\n"
        "/waivers.toml @maintainers\n"
        "/tach.toml @maintainers\n"
        "/.github/ @maintainers\n"
        "/**/conftest.py @maintainers\n"
    )


def _owners_action(root: Path) -> PlannedAction:
    for name in ("CODEOWNERS", "docs/CODEOWNERS"):
        if (root / name).exists() or (root / name).is_symlink():
            return PlannedAction(name, "suggest", _render_codeowners_snippet())
    return PlannedAction(".github/CODEOWNERS", "create", _render_codeowners_snippet())


def plan_init(
    root: Path,
    *,
    include_github: bool = False,
    python_version: str | None = None,
) -> list[PlannedAction]:
    """Compute idempotent init actions without modifying existing user configuration."""
    if python_version is not None and (
        not re.fullmatch(r"3\.[1-9]\d(?:\.\d+)?", python_version)
        or int(python_version.split(".")[1]) < MIN_MINOR
    ):
        msg = "Expected a numeric Python version of 3.12 or later"
        raise ValueError(msg)
    config = load_config(root)
    actions: list[PlannedAction] = []
    if config.policy_path is None:
        shared = (root / "slop-guard.toml").is_file() or not (root / "pyproject.toml").is_file()
        filename = "slop-guard.toml" if shared else "pyproject.toml"
        kind = "append" if (root / filename).is_file() else "create"
        controls = existing_controls(root, config)
        section = _render_section(root, config, controls, shared=shared)
        actions.append(PlannedAction(filename, kind, section, controls))
    if include_github:
        for path in (".github", ".github/workflows", WORKFLOW_FILENAME, ".github/CODEOWNERS"):
            if (root / path).is_symlink():
                msg = f"Refusing to initialize through symlink {path!r}"
                raise ValueError(msg)
    if include_github and not (root / WORKFLOW_FILENAME).exists():
        if python_version is None:
            python_version = _workflow_python(root, config.nested_projects)
        actions.append(
            PlannedAction(WORKFLOW_FILENAME, "create", _render_github_workflow(python_version))
        )

    codeowners_path = root / ".github/CODEOWNERS"
    if include_github and not codeowners_path.exists():
        actions.append(_owners_action(root))
    return actions


def apply_init(
    root: Path,
    *,
    include_github: bool = False,
    dry_run: bool = False,
    python_version: str | None = None,
) -> list[PlannedAction]:
    """Plan and optionally write idempotent initialization changes."""
    actions = plan_init(
        root,
        include_github=include_github,
        python_version=python_version,
    )
    if dry_run:
        return actions

    for action in actions:
        if action.kind == "suggest":
            continue
        target = root / action.rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if action.kind == "append" else "x"
        with target.open(mode, encoding="utf-8") as stream:
            stream.write(action.content)
    return actions
