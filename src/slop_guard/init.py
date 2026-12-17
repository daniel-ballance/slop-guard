"""Idempotent greenfield/brownfield repository initializer (never clobbers existing setups)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from slop_guard.config import DEFAULT_EXCLUDE_PATHS, detect_source_roots

WORKFLOW_FILENAME = ".github/workflows/slop-guard.yml"
ACTION_REF = "daniel-ballance/slop-guard@abc26aaa577d0a17653c937bc291f396dab2623f"


@dataclass(frozen=True, slots=True)
class PlannedAction:
    """Single file creation or append operation planned by `slop-guard init`."""

    rel_path: str
    kind: str
    content: str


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
    quoted = ", ".join(f'"{item}"' for item in items)
    return f"[{quoted}]"


def _render_pyproject_section(
    source_roots: tuple[str, ...],
    test_roots: tuple[str, ...],
    domain_paths: list[str],
    shim_paths: list[str],
    bootstrap_paths: list[str],
) -> str:
    lines = [
        "",
        "[tool.slop-guard]",
        f"source_roots = {_toml_list(source_roots)}",
        f"test_roots = {_toml_list(test_roots)}",
    ]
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


def _render_github_workflow(python_version: str) -> str:
    ref_expr = (
        "${{ github.event_name == 'pull_request' && format('origin/{0}', github.base_ref) || '' }}"
    )
    protect_expr = "${{ github.event_name == 'pull_request' && 'true' || 'false' }}"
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
        f'          policy-ref: "{ref_expr}"\n'
        f'          protect-configs: "{protect_expr}"\n'
    )


def _render_codeowners_snippet() -> str:
    return (
        "# slop-guard protected rubric paths (replace @maintainers with real handles)\n"
        "/pyproject.toml @maintainers\n"
        "/slop-guard.toml @maintainers\n"
        "/uv.lock @maintainers\n"
        "/waivers.toml @maintainers\n"
        "/tach.toml @maintainers\n"
        "/.github/ @maintainers\n"
        "/**/conftest.py @maintainers\n"
    )


def plan_init(
    root: Path,
    *,
    include_github: bool = False,
    python_version: str = "3.12",
) -> list[PlannedAction]:
    """Compute idempotent init actions without modifying existing user configuration."""
    pyproject_path = root / "pyproject.toml"
    parsed_pyproject: dict[str, object] = (
        tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        if pyproject_path.is_file()
        else {}
    )
    sg_path = root / "slop-guard.toml"
    parsed_sg: dict[str, object] = (
        tomllib.loads(sg_path.read_text(encoding="utf-8")) if sg_path.is_file() else {}
    )
    source_roots = detect_source_roots(
        root, DEFAULT_EXCLUDE_PATHS, parsed_pyproject=parsed_pyproject
    ) or ("src",)
    test_roots: tuple[str, ...] = ("tests",) if (root / "tests").is_dir() else ()
    domain_paths, shim_paths, bootstrap_paths = _detect_roles(root, source_roots)

    actions: list[PlannedAction] = []
    tool = parsed_pyproject.get("tool", {})
    has_section = (isinstance(tool, dict) and "slop-guard" in tool) or isinstance(
        parsed_sg.get("python"), dict
    )
    if not has_section:
        section = _render_pyproject_section(
            source_roots,
            test_roots,
            domain_paths,
            shim_paths,
            bootstrap_paths,
        )
        if pyproject_path.is_file():
            actions.append(PlannedAction("pyproject.toml", "append", section))
        else:
            header = f'[project]\nname = "{root.name}"\nversion = "0.1.0"\n'
            actions.append(PlannedAction("pyproject.toml", "create", header + section))

    if include_github and not (root / WORKFLOW_FILENAME).exists():
        actions.append(
            PlannedAction(WORKFLOW_FILENAME, "create", _render_github_workflow(python_version))
        )

    codeowners_path = root / ".github/CODEOWNERS"
    if include_github and not codeowners_path.exists():
        actions.append(PlannedAction(".github/CODEOWNERS", "create", _render_codeowners_snippet()))
    return actions


def apply_init(
    root: Path,
    *,
    include_github: bool = False,
    dry_run: bool = False,
    python_version: str = "3.12",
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
        target = root / action.rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if action.kind == "append" and target.is_file():
            existing = target.read_text(encoding="utf-8")
            sep = "" if existing.endswith("\n") else "\n"
            target.write_text(existing + sep + action.content, encoding="utf-8")
        else:
            target.write_text(action.content, encoding="utf-8")
    return actions
