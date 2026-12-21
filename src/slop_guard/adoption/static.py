"""Inject an oversized function, an inline suppression and an expired waiver into a copy."""

import json
from pathlib import Path

from slop_guard.adoption.engines import invoke
from slop_guard.adoption.inventory import Project, file_at, sources

MAX_FIXTURE_LINES = 10_000

SUPPRESSION = {"python": "no-hash-comments", "ts": "no-inline-suppression"}
TS_SOURCE = (".ts", ".tsx", ".mts", ".cts")
LABEL = {"python": "Python", "ts": "TypeScript"}


def _oversized(engine: str, cap: int) -> str:
    if engine == "python":
        return f"\n\ndef _guard_oversized():  {chr(35)} noqa\n" + "    pass\n" * cap
    body = "  total = total + 1;\n" * cap
    return (
        "\n\nexport function guardOversized(total: number): number {\n"
        f"  {chr(47) * 2} @ts-expect-error\n{body}  return total;\n}}\n"
    )


def static_challenge(root: Path, project: Project, tip: str, engine: str = "python") -> None:
    flags = ("--base", tip)
    status, report = invoke(engine, root, "check", *flags)
    if status:
        msg = f"Static challenge needs a passing control. {report.get('violations')}"
        raise ValueError(msg)
    files = sources(project, engine)
    if engine == "ts":
        files = {f for f in files if f.endswith(TS_SOURCE) and not f.endswith(".d.ts")}
    name = min(files, default=None)
    if name is None:
        msg = f"No {LABEL[engine]} production file for the shape challenge."
        raise ValueError(msg)
    path = file_at(root, name)
    cap = project.policy[engine].get("max_function_loc", 60)
    if not isinstance(cap, int) or cap > MAX_FIXTURE_LINES:
        msg = "Review the configured function size before running the challenge."
        raise ValueError(msg)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(_oversized(engine, cap))
    with file_at(root, "waivers.toml").open("a", encoding="utf-8") as stream:
        stream.write(
            '\n[[waiver]]\nrule = "'
            + SUPPRESSION[engine]
            + '"\npath = '
            + json.dumps(name)
            + '\nreason = "expired fixture"\nexpires = "2000-01-01"\n'
        )
    status, report = invoke(engine, root, "check", *flags)
    expected = {
        ("waivers.toml", "waiver-expired"),
        (name, "max-function-loc"),
        (name, SUPPRESSION[engine]),
    }
    violations = report.get("violations", [])
    found = {(v["path"], v["rule"]) for v in violations} if isinstance(violations, list) else set()
    if status != 1 or expected - found:
        msg = f"Static challenge did not reject {expected - found}. Review caps and waivers."
        raise ValueError(msg)
