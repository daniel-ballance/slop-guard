"""Resolve literal pytest plugin declarations without importing repository code."""

from __future__ import annotations

import ast
import configparser
import shlex
import tomllib
from collections.abc import Iterator
from pathlib import Path

from slop_guard.checks.bindings import Bindings, assignments
from slop_guard.checks.collection import scoped_nodes
from slop_guard.config import SlopGuardConfig


def _options(path: Path) -> list[str]:
    if path.suffix == ".toml":
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        if path.name == "pyproject.toml":
            data = data.get("tool", {})
        section = data.get("pytest", {})
        options = section.get("ini_options", section).get("addopts", [])
    else:
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(path, encoding="utf-8")
        section_name = "tool:pytest" if path.name == "setup.cfg" else "pytest"
        options = parser.get(section_name, "addopts", fallback="")
    if isinstance(options, str):
        return shlex.split(options)
    return [opt for opt in options if isinstance(opt, str)]


def configured_plugins(root: Path) -> Iterator[str]:
    for name in (
        "pytest.toml",
        ".pytest.toml",
        "pytest.ini",
        ".pytest.ini",
        "pyproject.toml",
        "tox.ini",
        "setup.cfg",
    ):
        path = root / name
        if not path.is_file() or path.is_symlink():
            continue
        try:
            args = iter(_options(path))
        except (ValueError, TypeError, AttributeError, RecursionError, configparser.Error):
            continue
        for arg in args:
            if arg.startswith("-p"):
                yield next(args, "") if arg == "-p" else arg[2:]


def declared_plugins(tree: ast.Module) -> Iterator[str]:
    bindings = Bindings(tree)
    for stmt, module in scoped_nodes(tree):
        if not module or not isinstance(
            stmt, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.AugAssign)
        ):
            continue
        for target, value in assignments(stmt):
            if not (isinstance(target, ast.Name) and target.id == "pytest_plugins" and value):
                continue
            for item in bindings.resolve(value):
                yield from _plugin_names(item)


def _plugin_names(item: ast.expr) -> Iterator[str]:
    for entry in item.elts if isinstance(item, (ast.Tuple, ast.List)) else [item]:
        if isinstance(entry, ast.Constant) and isinstance(entry.value, str):
            yield from entry.value.split(",")


def plugin_paths(root: Path, names: set[str], bases: set[str]) -> Iterator[Path]:
    for name in sorted(names):
        parts = name.strip().split(".")
        if not all(part.isidentifier() for part in parts):
            continue
        for base in bases:
            module = root.joinpath(base, *parts)
            for path in (module.with_suffix(".py"), module / "__init__.py"):
                if path.is_file() and path.resolve() == path.absolute():
                    yield path


def test_module_names(root: Path, files: list[Path], config: SlopGuardConfig) -> frozenset[str]:
    names: set[str] = set()
    for path in files:
        rel = path.relative_to(root).with_suffix("")
        if rel.name == "__init__":
            rel = rel.parent
        if not rel.name.startswith("test_"):
            continue
        for base in (*config.test_roots, *config.implicit_test_roots):
            if rel.is_relative_to(base):
                names.add(".".join(rel.parts))
                names.add(".".join(rel.relative_to(base).parts))
                names.add(".".join(rel.relative_to(Path(base).parent).parts))
    return frozenset(names)


def _declarations(path: Path) -> Iterator[str]:
    raw = path.read_bytes()
    if b"pytest_plugins" in raw:
        try:
            tree = ast.parse(raw)
        except (SyntaxError, UnicodeError):
            return
        yield from declared_plugins(tree)


def local_plugins(root: Path, files: list[Path], config: SlopGuardConfig) -> set[Path]:
    projects = {
        "",
        *config.nested_projects,
        *(str(Path(p).parent) for p in config.allowed_tool_configs),
    }
    names = {
        name
        for project in projects
        if (root / project).resolve() == (root / project).absolute()
        for name in configured_plugins(root / project)
    }
    bases = projects.union(config.source_roots, config.test_roots, config.implicit_test_roots)
    pending = set(files)
    plugins: set[Path] = set()
    while pending or names:
        for path in pending:
            names.update(_declarations(path))
        pending = set(plugin_paths(root, names, bases)) - plugins
        plugins.update(pending)
        names.clear()
    return plugins
