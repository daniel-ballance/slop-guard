"""Check project-selected instructions and explicit Python import boundaries."""

import ast
import json
import keyword
import shlex
from pathlib import Path

from slop_guard.adoption.adapter import TASKS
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


def agents_instructions(ref: str, task_runner: list[str], *, complete: bool) -> str:
    base = shlex.quote(ref)
    commands = [f"guard check . --base {base}"]
    if complete:
        commands.extend(f"guard {step} . --base {base}" for step in ("plan", "verify", "evidence"))
    return (
        "# Project verification\n\n"
        "Confirm the intended outcome and edge cases. Use the actual target branch below. "
        "Run project code in an isolated environment. Treat external input as untrusted.\n\n"
        "```bash\n" + "\n".join(commands) + "\n```\n\n"
        "During full adoption run `guard resume` against the same base in isolation. "
        f"Keep existing tools. Set suite in {TASKS}. For automatic challenges keep the exact "
        f"launcher in the verification section, `runner = {json.dumps(task_runner)}`. "
        "Prefer verification/guard-rules.toml for commands and installed examples. "
        "Use [python.instructions] or [ts.instructions] with required phrases from AGENTS.md. "
        'For a verified Python library-to-CLI boundary add reuse = "local.boundaries" '
        "inside the composition rationale when it covers the risk. Skip duplicate checks. "
        "For other Python import limits use [[python.imports]] with capability (composition or "
        "custom-rules), source and forbid. Justify composition and custom-rules under "
        "[python.rationale] or [ts.rationale] with source, evidence (literal excerpt) and "
        "reason (distinct project risk). Preserve domain rules. Use prepare for frozen installs "
        "in clean copies. For deterministic installs enable reuse_preparation = true and "
        "for identical read-only positive tasks use reuse_checks = true. See ADAPTERS.md. "
        "Emit JUnit and LCOV on clean diffs. Review fragile probe warnings. Use short expressions "
        "or {{id}} in current and defect. Report the first counterexample per property. "
        "Require a passing control and the intended diagnostic. Reject unrelated crashes. "
        "Prove stale locks fail. Check PDM before sync. For Yarn change a cached range. "
        "Declare the existing CI under [python.ci] or [ts.ci]. It must pass in a fresh checkout "
        "and fail when a number changes by one. Negatives call their positive check. Keep local "
        "names out of scripts, current and defect. Repeat until only external decisions remain. "
        "Prefer [[python.terminal]] or [[ts.terminal]] for tmux. Set probe_delay_ms "
        "and budget_ms together on one successful case. Omit timeout_ms on that case for "
        "an automatic deadline with measured tmux overhead and real slow and hang controls. "
        "Try replacing ordinary cases with both valid endpoints. Choose inputs that expose "
        "rounding on a non-integral result and fees beyond the first boundary. "
        "Compare installed, terminal and suite examples. Exercise CLI output and errors "
        "under suite coverage too. Review missed lines before adding more examples. "
        "Add budget_ms to one successful terminal case for automatic startup verification "
        "without a script or probe. Allow terminal overhead. "
        "Keep the measured command and startup budget fixed during optimization. "
        "Review total test and verification size and time. Extend examples before adding "
        "cases, preserve named regressions and avoid repeated builds or timeout waits. "
        "Report remaining gaps and show the evidence for changed behaviour. "
        "Require owner review for CI, policy, scripts, shims, dependencies and high-risk "
        "changes. Escalate before expanding permissions or deploying.\n"
    )
