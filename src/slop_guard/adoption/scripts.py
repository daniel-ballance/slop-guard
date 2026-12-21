"""Find project check scripts that quote production code by a local variable name."""

import ast
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from slop_guard.adoption.budgets import MANIFEST
from slop_guard.adoption.fragments import NAME
from slop_guard.adoption.inventory import Project, file_at, sources

GENERATED = {
    "verification/run-guard",
    "verification/check-rules",
    "verification/check-local",
    "verification/check-installed",
}
CODE = {"", ".py", ".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx", ".sh"}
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


def production(project: Project) -> set[str]:
    return {name for engine in project.engines for name in sources(project, engine)}


def files(project: Project, argv: object) -> list[str]:
    if not isinstance(argv, list):
        return []
    names = [arg.removeprefix("./") for arg in argv if isinstance(arg, str)]
    return [name for name in names if name in project.files]


def candidates(project: Project, checks: dict) -> list[str]:
    roots = ["verification", "scripts"]
    for engine in project.engines:
        declared = project.policy.get(engine, {}).get("test_roots", ["tests"])
        if isinstance(declared, list):
            roots.extend(str(root) for root in declared)
    named = {name for argv in checks.values() for name in files(project, argv)}
    skipped = production(project) | GENERATED
    return [
        name
        for name in sorted(project.files)
        if name not in skipped
        and PurePosixPath(name).suffix in CODE
        and (name in named or any(name.startswith(root + "/") for root in roots))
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
    pool = {name: text_of(project, name) for name in candidates(project, checks)}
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
