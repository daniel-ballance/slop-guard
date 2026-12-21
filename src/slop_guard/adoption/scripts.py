"""Find project check scripts and probes that depend on a production local variable name."""

import ast
import re
import tomllib
from dataclasses import dataclass
from pathlib import PurePosixPath

from slop_guard.adoption.adapter import TASKS
from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.fragments import IDENTIFIER, NAME
from slop_guard.adoption.inventory import (
    Project,
    exclude_paths,
    file_at,
    read,
    sources,
    table,
)
from slop_guard.adoption.timing import ONCE
from slop_guard.defaults import DEFAULT_EXCLUDE_PATHS
from slop_guard.discovery import is_path_excluded, norm_rel

GENERATED = {
    "verification/run-guard",
    "verification/check-rules",
    "verification/check-local",
    "verification/check-installed",
}
CODE = {"", ".py", ".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx", ".sh"}
ENGINE_SUFFIXES: dict[str, frozenset[str]] = {
    "python": frozenset({".py"}),
    "ts": frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx"}),
}
MAX_SCRIPT = 200_000
MAX_FINDINGS = 40
MIN_QUOTE = 5
MAX_QUOTE = 200
MIN_STEM = 3
LITERAL = re.compile(r"""(['"`])((?:\\.|(?!\1)[^\\\n])*)\1""")
DECLARED = re.compile(r"(?m)^[ \t]+(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=")


@dataclass(frozen=True)
class Quote:
    script: str
    source: str
    name: str
    literal: str


@dataclass(frozen=True)
class Named:
    index: int
    key: str
    source: str
    field: str
    name: str


def checks_for(project: Project, engine: str) -> dict:
    tasks = tomllib.loads(read(project.root, TASKS))
    return table(table(tasks.get(engine, {})).get("checks", {}))


def production(project: Project) -> set[str]:
    return {name for engine in project.engines for name in sources(project, engine)}


def files(project: Project, argv: object) -> list[str]:
    if not isinstance(argv, list):
        return []
    names = [arg.removeprefix("./") for arg in argv if isinstance(arg, str)]
    return [name for name in names if name in project.files]


def _test_scopes(project: Project) -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    scopes: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}
    for engine in project.engines:
        policy = project.policy.get(engine, {})
        declared = policy.get("test_roots", ["tests"])
        if isinstance(declared, list):
            roots = tuple(norm_rel(str(r)) for r in declared)
            scopes[engine] = (roots, exclude_paths(policy, DEFAULT_EXCLUDE_PATHS))
    return scopes


def _matches_root(name: str, root: str) -> bool:
    return name == root or name.startswith(root + "/")


def _file_engine(name: str) -> str | None:
    suffix = PurePosixPath(name).suffix
    for engine, suffixes in ENGINE_SUFFIXES.items():
        if suffix in suffixes:
            return engine
    return None


def _in_any_scope(name: str, scopes: list[tuple[tuple[str, ...], tuple[str, ...]]]) -> bool:
    matched = [ex for roots, ex in scopes if any(_matches_root(name, r) for r in roots)]
    return bool(matched) and all(not is_path_excluded(name, ex) for ex in matched)


def _in_test_scope(
    name: str,
    scopes: dict[str, tuple[tuple[str, ...], tuple[str, ...]]],
    engine: str | None,
) -> bool:
    owner = _file_engine(name)
    if engine is not None:
        if owner in scopes and is_path_excluded(name, scopes[owner][1]):
            return False
        selected = [scopes[engine]] if engine in scopes else []
        return _in_any_scope(name, selected)
    selected = [scopes[owner]] if owner in scopes else list(scopes.values())
    return _in_any_scope(name, selected)


def candidates(project: Project, checks: dict, engine: str | None = None) -> list[str]:
    base_roots = ("verification", "scripts")
    scopes = _test_scopes(project)
    named = {name for argv in checks.values() for name in files(project, argv)}
    skipped = production(project) | GENERATED
    return [
        name
        for name in sorted(project.files)
        if name not in skipped
        and PurePosixPath(name).suffix in CODE
        and (
            name in named
            or any(name.startswith(root + "/") for root in base_roots)
            or _in_test_scope(name, scopes, engine)
        )
    ]


def text_of(project: Project, name: str) -> str:
    try:
        path = file_at(project.root, name)
        if not path.is_file() or path.stat().st_size > MAX_SCRIPT:
            return ""
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def mentions(text: str, name: str) -> bool:
    stem = PurePosixPath(name).name.split(".")[0]
    return len(stem) >= MIN_STEM and bool(re.search(rf"(?<![\w$]){re.escape(stem)}(?![\w$])", text))


def local_names(engine: str, text: str) -> set[str]:
    if engine != "python":
        return set(DECLARED.findall(text))
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return set()
    names: set[str] = set()
    for scope in ast.walk(tree):
        if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        nodes = list(ast.walk(scope))
        shared = {
            n for node in nodes if isinstance(node, ast.Global | ast.Nonlocal) for n in node.names
        }
        names.update(
            node.id
            for node in nodes
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        )
        names -= shared
    return names


def _quoted(script: str, source: str, names: set[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for match in LITERAL.finditer(script):
        literal = re.sub(r"\\(.)", r"\1", match[2])
        if (
            not MIN_QUOTE <= len(literal) <= MAX_QUOTE
            or literal not in source
            or not re.search(r"[^\w\s$]", literal)
        ):
            continue
        for name in names.intersection(NAME.findall(literal)):
            found.setdefault(name, literal)
    return found


def findings(project: Project, engine: str, checks: dict) -> list[Quote]:
    rows: list[Quote] = []
    pool = {name: text_of(project, name) for name in candidates(project, checks, engine=engine)}
    for source in sources(project, engine):
        text = text_of(project, source)
        names = local_names(engine, text)
        if not names:
            continue
        for script, body in pool.items():
            rows.extend(
                Quote(script, source, name, literal)
                for name, literal in sorted(_quoted(body, text, names).items())
            )
        if len(rows) >= MAX_FINDINGS:
            break
    return rows[:MAX_FINDINGS]


def advice(rows: list[Quote]) -> list[str]:
    notes = []
    for script in sorted({row.script for row in rows}):
        own = [row for row in rows if row.script == script]
        names = ", ".join(sorted({repr(row.name) for row in own}))
        notes.append(
            f"Fragile script {script} quotes {own[0].literal!r} from {own[0].source} and "
            f"depends on local names {names}. A rename leaves it matching nothing. Match the "
            "expression without the local name, capture the name with a pattern, or declare "
            f"the edit as a probe with {{{{id}}}} in {MANIFEST}. Compare the file text before "
            "and after each edit. Declare the project's CI under ci in the same file and "
            "Slop Guard tests a neutral rename for you."
        )
    return notes


def named(project: Project, engine: str, probes: object) -> list[Named]:
    files = sources(project, engine)
    rows: list[Named] = []
    for index, probe in enumerate(probes if isinstance(probes, list) else []):
        raw = probe.get("source") if isinstance(probe, dict) else None
        source = norm_rel(raw) if isinstance(raw, str) and raw.strip() else ""
        if source not in files:
            continue
        names = local_names(engine, text_of(project, source))
        for field in ("current", "slow", "defect"):
            value = probe.get(field)
            if isinstance(value, str):
                tokens = NAME.findall(value.replace(IDENTIFIER, " ").replace(ONCE, " "))
                rows.extend(
                    Named(index, str(probe.get("capability")), source, field, name)
                    for name in sorted(names.intersection(tokens))
                )
    return rows


def probe_advice(rows: list[Named]) -> list[str]:
    notes = []
    for index in sorted({row.index for row in rows}):
        own = [row for row in rows if row.index == index]
        names = ", ".join(sorted({repr(row.name) for row in own}))
        fields = " and ".join(sorted({row.field for row in own}))
        notes.append(
            f"Fragile probe {own[0].key} in {MANIFEST} names local {names} from "
            f"{own[0].source} in {fields}. A rename leaves it stale or failing for the wrong "
            "reason. Capture one name with {{id}} in current, shorten current to text without "
            "local names and keep other locals out of defect. Declare the project's CI under "
            "ci in the same file and Slop Guard tests a neutral rename for you."
        )
    return notes
