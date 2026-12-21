"""Check project-selected instructions and explicit Python import boundaries."""

import ast
import keyword
from pathlib import Path

from slop_guard.adoption.inventory import Project, file_at, read
from slop_guard.discovery import norm_rel

IMPORT_KEYS = ("composition", "custom-rules")
MISSING = "AGENTS.md missing required guidance"
FORBIDDEN = "Forbidden import"


def _strings(items: object) -> bool:
    return (
        isinstance(items, list)
        and bool(items)
        and all(isinstance(v, str) and v.strip() for v in items)
    )


def _module(name: str) -> bool:
    return all(p.isidentifier() and not keyword.iskeyword(p) for p in name.split("."))


def validate(settings: dict) -> None:
    if "instructions" in settings:
        rule = settings["instructions"]
        if (
            not isinstance(rule, dict)
            or rule.keys() - {"required", "max_lines"}
            or not _strings(rule.get("required"))
            or type(rule.get("max_lines", 1)) is not int
            or rule.get("max_lines", 1) <= 0
        ):
            msg = "Use instructions.required with AGENTS.md phrases and optional max_lines."
            raise ValueError(msg)
    if "imports" in settings:
        rows = settings["imports"]
        if not isinstance(rows, list) or not rows:
            msg = "Use one or more [[python.imports]] tables."
            raise ValueError(msg)
        seen = set()
        for row in rows:
            if (
                not isinstance(row, dict)
                or row.keys() != {"capability", "source", "forbid"}
                or row["capability"] not in IMPORT_KEYS
                or not isinstance(row["source"], str)
                or not norm_rel(row["source"]).endswith(".py")
                or not _strings(row["forbid"])
                or not all(_module(name) for name in row["forbid"])
            ):
                msg = "Set imports capability (composition or custom-rules), source and forbid."
                raise ValueError(msg)
            for name in row["forbid"]:
                key = (norm_rel(row["source"]), name)
                if key in seen:
                    msg = f"Duplicate import restriction {key}. Choose distinct rules."
                    raise ValueError(msg)
                seen.add(key)


def instructions(root: Path, rule: dict) -> None:
    text = read(root, "AGENTS.md")
    missing = [item for item in rule["required"] if item not in text]
    if missing:
        msg = f"{MISSING}. Restore {missing!r}."
        raise ValueError(msg)
    if "max_lines" in rule and len(text.splitlines()) > rule["max_lines"]:
        msg = f"Shorten AGENTS.md to {rule['max_lines']} lines."
        raise ValueError(msg)


def _names(node: ast.Import | ast.ImportFrom, package: tuple[str, ...]) -> list[str]:
    if isinstance(node, ast.Import):
        return [i.name for i in node.names]
    parts = list(package[: len(package) + 1 - node.level]) if node.level else []
    if node.module is not None:
        parts.append(node.module)
    prefix = ".".join(parts)
    return [prefix, *[".".join([*parts, i.name]) for i in node.names]]


def imports(project: Project, roots: dict[str, str], rule: dict) -> None:
    name = norm_rel(rule["source"])
    if name not in roots:
        msg = f"Expected a production Python source in imports. Check {name!r} and source_roots."
        raise ValueError(msg)
    path = file_at(project.root, name)
    root = Path(roots[name])
    relative = Path(name).relative_to(root) if root != Path(name) else Path(path.name)
    package = relative.parent.parts
    if (project.root / root / "__init__.py").is_file():
        package = (root.name, *package)
    try:
        tree = ast.parse(path.read_bytes(), filename=name)
    except SyntaxError as exc:
        msg = f"Cannot check imports in {name}. {exc}"
        raise ValueError(msg) from exc
    for node in ast.walk(tree):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        for module in _names(node, package):
            for banned in rule["forbid"]:
                if module == banned or module.startswith(banned + "."):
                    msg = f"{FORBIDDEN} {banned} in {name}:{node.lineno}. Move the dependency."
                    raise ValueError(msg)
