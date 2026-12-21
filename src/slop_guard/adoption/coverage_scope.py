"""Scope Python pytest coverage commands to repository roots."""

import tomllib
from pathlib import Path, PureWindowsPath

from slop_guard.adoption.coverage_config import coverage_mode
from slop_guard.adoption.inventory import Project
from slop_guard.adoption.stacks import MANAGERS, SUITES
from slop_guard.defaults import DEFAULT_EXCLUDE_PATHS
from slop_guard.discovery import detect_source_roots, norm_rel

_GENERATED_SHAPES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = tuple(
    (full[: full.index("--cov")], full[full.index("--cov") + 1 :])
    for manager in MANAGERS["python"].values()
    for suite in SUITES["python"]
    if (full := (*manager.prefix, *suite.command))
)


def _normalize_one(item: object) -> str:
    if not isinstance(item, str):
        msg = "Expected each source root to be a string."
        raise TypeError(msg)
    if "\0" in item or "{" in item or "}" in item:
        msg = f"Invalid character in source root: {item!r}"
        raise ValueError(msg)
    stripped = item.strip()
    if not stripped or stripped.startswith("-") or PureWindowsPath(stripped).drive:
        msg = f"Expected a relative source root path: {item!r}"
        raise ValueError(msg)
    path = Path(stripped.replace("\\", "/"))
    if path.anchor or ".." in path.parts:
        msg = f"Expected a repository-relative source root without traversal: {item!r}"
        raise ValueError(msg)
    norm = path.as_posix()
    if norm.startswith("-"):
        msg = f"Source root must not normalize to an option flag: {item!r}"
        raise ValueError(msg)
    if Path(norm).suffix in {".py", ".pyi"}:
        return Path(norm).parent.as_posix()
    return norm


def normalize_roots(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        msg = "Expected a list or tuple of source roots."
        raise TypeError(msg)
    roots = {_normalize_one(item) for item in raw}
    if not roots:
        msg = "Expected at least one source root."
        raise ValueError(msg)
    return (".",) if "." in roots else tuple(sorted(roots))


def preview_roots(preview: str) -> object:
    if not preview:
        return None
    section = tomllib.loads(preview).get("python")
    return section.get("source_roots") if isinstance(section, dict) else None


def python_source_roots(project: Project, explicit: object = None) -> tuple[str, ...]:
    if explicit is not None:
        return normalize_roots(explicit)
    policy = project.policy.get("python", {})
    if "source_roots" in policy:
        return normalize_roots(policy["source_roots"])
    raw_excludes = policy.get("exclude_paths")
    excludes = (
        tuple(norm_rel(item) for item in raw_excludes if isinstance(item, str))
        if isinstance(raw_excludes, list)
        else DEFAULT_EXCLUDE_PATHS
    )
    detected = detect_source_roots(
        project.root, excludes, parsed_pyproject=project.manifests["python"]
    )
    if detected:
        return normalize_roots(detected)
    scripts = sorted(
        path
        for path in project.files
        if "/" not in path
        and path.endswith(".py")
        and path != "conftest.py"
        and not path.startswith("test_")
    )
    return normalize_roots(scripts) if scripts else ("src",)


def _is_bare_cov(command: list[str] | tuple[str, ...], index: int) -> bool:
    return command[index] == "--cov" and (
        index + 1 == len(command) or command[index + 1].startswith("-")
    )


def has_bare_cov(command: list[str] | tuple[str, ...]) -> bool:
    return any(_is_bare_cov(command, index) for index in range(len(command)))


def omit_bare_cov(command: list[str] | tuple[str, ...]) -> list[str]:
    return [arg for index, arg in enumerate(command) if not _is_bare_cov(command, index)]


def scope_pytest_command(command: list[str] | tuple[str, ...], roots: tuple[str, ...]) -> list[str]:
    normalized = normalize_roots(roots)
    scoped: list[str] = []
    for index, arg in enumerate(command):
        if _is_bare_cov(command, index):
            scoped.extend(f"--cov={root}" for root in normalized)
        else:
            scoped.append(arg)
    return scoped


def scope_python(
    project: Project,
    command: list[str],
    warnings: list[str] | None = None,
    roots: object = None,
) -> list[str]:
    mode = coverage_mode(project, warnings)
    if mode == "bare":
        return list(command)
    if mode == "omit":
        return omit_bare_cov(command)
    return scope_pytest_command(command, python_source_roots(project, explicit=roots))


def generated_parts(
    command: list[str] | tuple[str, ...],
) -> tuple[list[str], list[str]] | None:
    for head, tail in _GENERATED_SHAPES:
        if len(command) < len(head) + len(tail):
            continue
        tail_start = len(command) - len(tail)
        if tuple(command[: len(head)]) != head or tuple(command[tail_start:]) != tail:
            continue
        middle = list(command[len(head) : tail_start])
        if (
            not middle
            or middle == ["--cov"]
            or all(arg.startswith("--cov=") and len(arg) > len("--cov=") for arg in middle)
        ):
            return [*head, "--cov", *tail], middle
    return None


def same_generated_suite(actual: object, expected: object) -> bool:
    if not (isinstance(actual, list) and isinstance(expected, list)):
        return False
    if not (all(isinstance(a, str) for a in actual) and all(isinstance(a, str) for a in expected)):
        return False
    left, right = generated_parts(actual), generated_parts(expected)
    return left is not None and right is not None and left[0] == right[0]
