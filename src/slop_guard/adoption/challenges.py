"""Exercise the actual positive command with passing and failing disposable candidates."""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from slop_guard.adoption import guidance, preparation, rules, startup, terminal, toolchains
from slop_guard.adoption.engines import invoke
from slop_guard.adoption.inventory import SUFFIXES, Project, file_at, sources
from slop_guard.adoption.local import CheckError, FailureKind, prepare, resolve_edit
from slop_guard.adoption.prepared import checkout, snapshot
from slop_guard.adoption.replay import _git
from slop_guard.adoption.timing import replacement
from slop_guard.discovery import norm_rel
from slop_guard.git import git_top_level, rev_parse_commit

MAX_FIXTURE_LINES = 10_000


def base(root: Path) -> str:
    plan = json.loads(os.getenv("SLOP_GUARD_PLAN", "{}"))
    return rev_parse_commit(root, plan.get("base_sha", "origin/main"))


def _diagnostic(output: str) -> str:
    """Prefer pytest error lines over source excerpts displayed in a failure traceback."""
    plain = re.sub(r"\x1b\[[0-9;]*m", "", output)
    if " FAILURES =" in plain or " short test summary info =" in plain:
        messages = re.findall(r"^E[ \t]+(.+)$", plain, re.MULTILINE)
        if messages:
            return "\n".join(messages)
    before, exception, trace = plain.partition("Traceback (most recent call last):")
    if exception:
        return before + "\n".join(line for line in trace.splitlines() if not line.startswith(" "))
    return plain


@dataclass(frozen=True)
class Trial:
    root: Path
    engine: str
    key: str
    command: list[str]

    def run(self, *expected: str, path: str = "") -> str:
        result = subprocess.run(
            self.command,
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
            env=preparation.environment(self.key),
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
        output = result.stdout + result.stderr
        if not expected and not result.returncode:
            return output
        diagnostic = _diagnostic(output)
        if self.key == "supply" and expected and "in our cache (possible versions" in diagnostic:
            msg = "Yarn cache miss. Request a range including the locked version."
            raise CheckError(FailureKind.WRONG_FAILURE, msg)
        if (
            result.returncode > 0
            and any(reason.casefold() in diagnostic.casefold() for reason in expected)
            and (not path or re.search(rf"(?<![\w.-]){re.escape(path)}(?![\w.-])", diagnostic))
        ):
            return output
        outcome = f"a rejection mentioning {expected} and {path!r}" if expected else "a pass"
        msg = (
            f"Challenge for adoption.{self.key} expected {outcome}, got exit {result.returncode}."
            f" Check scope and [{self.engine}] prepare in verification/guard-tasks.toml.\n"
            f"{output[-3000:]}"
        )
        kind = FailureKind.FAILED_CONTROL
        if expected:
            kind = FailureKind.WRONG_FAILURE if result.returncode else FailureKind.MISSED_DEFECT
        raise CheckError(kind, msg)

    def types(self, project: Project) -> None:
        names = sources(project, self.engine) | sources(project, self.engine, tests=True)
        chosen = {root: name for name, root in names.items()}
        if not chosen:
            msg = "No source or test files for a type challenge."
            raise ValueError(msg)
        if self.engine == "python":
            check = (
                "\n\ndef _guard_count(count: int) -> int:\n    return count\n"
                "\n\ndef _guard_use() -> int:\n    return _guard_count({value})\n"
            )
        else:
            check = "\nfunction guardCount(n: number) { return n; }\nguardCount({value});\n"
        for name in sorted(chosen.values()):
            target = file_at(self.root, name)
            original = target.read_text(encoding="utf-8")
            target.write_text(original + check.replace("{value}", "1"), encoding="utf-8")
            self.run()
            target.write_text(original + check.replace("{value}", '"bad"'), encoding="utf-8")
            self.run(*toolchains.type_errors(self.engine, self.command), path=target.name)
            target.write_text(original, encoding="utf-8")

    def history(self) -> None:
        for subject, required in (
            ("fix(guard): accept a valid subject", ()),
            ("updated stuff", ("updated stuff", "conventional commit")),
        ):
            _git(
                self.root,
                "-c",
                "user.name=Guard",
                "-c",
                "user.email=guard@example.invalid",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                subject,
            )
            self.run(*required)

    def duplicates(self, project: Project, lines: int) -> None:
        paths = sources(project, self.engine)
        if not paths:
            msg = "No production sources for the duplication challenge."
            raise ValueError(msg)
        directory = file_at(self.root, next(iter(paths))).parent
        suffix = SUFFIXES[self.engine][0]
        first, second = (directory / (name + suffix) for name in ("guard_left", "guard_right"))
        if first.exists() or second.exists():
            msg = "Reserved duplicate probe files already exist."
            raise ValueError(msg)
        first.write_text(block(self.engine, "left", lines, 0), encoding="utf-8")
        second.write_text(block(self.engine, "right", lines, 200), encoding="utf-8")
        self.run()
        second.write_text(block(self.engine, "right", lines, 0), encoding="utf-8")
        self.run("duplicate", "clone detected")

    def passing(self, failure: str, *, slow: bool = False) -> None:
        try:
            output = self.run()
        except CheckError as exc:
            if not slow:
                raise
            msg = (
                f"Slow valid control failed for {self.key}. Check the deadline against "
                f"the supported budget before tightening it. {exc}"
            )
            raise CheckError(FailureKind.FAILED_CONTROL, msg) from exc
        if failure.casefold() in output.casefold():
            control = "slow control" if slow else "passing control"
            msg = f"Choose a specific failure for {self.key}. The {control} already prints it."
            raise CheckError(FailureKind.WRONG_FAILURE, msg)

    def clock(self, probe: dict, args: list[str]) -> None:
        failure = probe["failure"]
        self.passing(failure)
        samples = {probe["slow_ms"]: True, probe["defect_ms"]: False}
        if "budget_ms" in probe:
            samples[probe["budget_ms"]] = True
            samples[probe["budget_ms"] + 1] = False
        for elapsed, passing in sorted(samples.items()):
            command = [*args, f"--guard-elapsed-ms={elapsed}"]
            trial = Trial(self.root, self.engine, self.key, command)
            if passing:
                trial.passing(failure, slow=True)
            else:
                trial.run(failure)

    def edit(self, project: Project, probe: dict[str, str]) -> None:
        name = norm_rel(probe["source"])
        target = file_at(self.root, name)
        text = (
            target.read_text(encoding="utf-8") if name in project.files and target.is_file() else ""
        )
        probe = resolve_edit(text, probe)
        if name.startswith("verification/") or text.count(probe["current"]) != 1:
            msg = (
                f"Stale probe for {self.key}. Expected exactly one matching source fragment "
                f"in {name} outside verification/. Found {text.count(probe['current'])} for "
                f"{probe['current'][:160]!r}. Update current and defect together after a rename "
                "in verification/guard-rules.toml. Preserve the intended diagnostic."
            )
            raise CheckError(FailureKind.STALE_PROBE, msg)
        self.passing(probe["failure"])
        modified = int(target.stat().st_mtime)

        def write(content: str, version: int) -> None:
            target.write_text(content, encoding="utf-8")
            os.utime(target, (modified, modified + version))

        try:
            for field in ("slow", "defect"):
                if field not in probe:
                    continue
                slow = field == "slow"
                with replacement(self.engine, probe[field], slow=slow) as edit:
                    write(text.replace(probe["current"], edit), 1 if slow else 2)
                    if slow:
                        self.passing(probe["failure"], slow=True)
                    else:
                        self.run(probe["failure"], path=target.name if self.key == "format" else "")
        finally:
            write(text, 3)


def block(engine: str, name: str, lines: int, offset: int) -> str:
    values = range(offset + 1, offset + max(lines, 12) + 1)
    if engine == "python":
        body = "".join(f"    total = total * 2 + {i}\n" for i in values)
        return (
            f"def guard_{name}(total: int) -> int:\n{body}    return total\n\n\nguard_{name}(1)\n"
        )
    body = "".join(f"  total = total * 2 + {i};\n" for i in values)
    return f"export function guard_{name}(total: number) {{\n{body}  return total;\n}}\n"


def static_challenge(root: Path, project: Project, tip: str) -> None:
    flags = ("--base", tip)
    status, report = invoke("python", root, "check", *flags)
    if status:
        msg = f"Static challenge needs a passing control. {report.get('violations')}"
        raise ValueError(msg)
    files = sources(project, "python")
    name = next(iter(files), None)
    if name is None:
        msg = "No Python production file for the shape challenge."
        raise ValueError(msg)
    path = file_at(root, name)
    cap = project.policy["python"].get("max_function_loc", 60)
    if not isinstance(cap, int) or cap > MAX_FIXTURE_LINES:
        msg = "Review the configured function size before running the challenge."
        raise ValueError(msg)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(f"\n\ndef _guard_oversized():  {chr(35)} noqa\n" + "    pass\n" * cap)
    with file_at(root, "waivers.toml").open("a", encoding="utf-8") as stream:
        stream.write(
            '\n[[waiver]]\nrule = "no-hash-comments"\npath = '
            + json.dumps(name)
            + '\nreason = "expired fixture"\nexpires = "2000-01-01"\n'
        )
    status, report = invoke("python", root, "check", *flags)
    expected = {
        ("waivers.toml", "waiver-expired"),
        (name, "max-function-loc"),
        (name, "no-hash-comments"),
    }
    violations = report.get("violations", [])
    found = {(v["path"], v["rule"]) for v in violations} if isinstance(violations, list) else set()
    if status != 1 or expected - found:
        msg = f"Static challenge did not reject {expected - found}. Review caps and waivers."
        raise ValueError(msg)


def challenge(project: Project, engine: str, key: str, command: list[str], settings: dict) -> None:
    top = git_top_level(project.root)
    if top is None:
        msg = "Challenges require Git history."
        raise ValueError(msg)
    internal = key == "static" or (
        key in {"history", "duplication"}
        and command == rules.command(engine, key)
        and key not in settings.get("checks", {})
    )
    with checkout(top, base(project.root), reuse=not internal) as copy:
        trial = Trial(copy / project.root.relative_to(top), engine, key, command)
        if not internal:
            manager = project.manager(engine)
            steps = preparation.commands(
                manager if manager and manager.lock in project.files else None,
                engine,
                preparation.custom(project.root, engine),
                startup=key == "performance" and bool(startup.cases(settings)),
            )
            with snapshot(copy, steps) as restored:
                if not restored:
                    prepare(engine, steps, lambda args: Trial(trial.root, engine, key, args).run())
        if key == "static":
            static_challenge(trial.root, project, base(project.root))
        elif key == "types":
            trial.types(project)
        elif key == "format" and not any(p["capability"] == key for p in settings.get("probe", [])):
            _format(trial, project)
        elif key == "history":
            trial.history()
        elif key == "duplication":
            trial.duplicates(project, settings.get("duplicate_lines", 8))
        else:
            _declared(trial, project, settings)


def _format(trial: Trial, project: Project) -> None:
    failure = toolchains.diagnostics(trial.engine, trial.command)
    if not failure:
        msg = "Declare a format probe in verification/guard-rules.toml for a custom command."
        raise ValueError(msg)
    trial.run()
    name = toolchains.misformat(project, trial.engine, trial.root, trial.command)
    trial.run(*failure, path=name)


def _declared(trial: Trial, project: Project, settings: dict) -> None:
    key = trial.key
    probes = [p for p in settings.get("probe", []) if p["capability"] == key]
    delayed = [t for t in settings.get("terminal", []) if "probe_delay_ms" in t]
    if key == "terminal" and delayed:
        trial.passing("terminal deadline exceeded")
        for case in delayed:
            terminal.challenge(trial.root, case)
    elif key == "performance" and startup.cases(settings):
        trial.passing(startup.LIMIT)
        startup.challenge(startup.cases(settings)[0])
    elif key == "instructions" and key in settings:
        trial.passing(guidance.MISSING)
        target = file_at(trial.root, "AGENTS.md")
        marker = settings[key]["required"][0]
        target.write_text(target.read_text(encoding="utf-8").replace(marker, ""), encoding="utf-8")
        trial.run(guidance.MISSING)
        target.write_text(
            file_at(project.root, "AGENTS.md").read_text(encoding="utf-8"), encoding="utf-8"
        )
    elif any(p["capability"] == key for p in settings.get("imports", [])):
        _imports(trial, settings)
    elif not probes:
        msg = f"Missing declared probe for {key}."
        raise ValueError(msg)
    for probe in probes:
        if "slow_ms" in probe:
            trial.clock(probe, settings["checks"][key])
        else:
            trial.edit(project, probe)


def _imports(trial: Trial, settings: dict) -> None:
    trial.passing(guidance.FORBIDDEN)
    for rule in settings["imports"]:
        if rule["capability"] == trial.key:
            target = file_at(trial.root, norm_rel(rule["source"]))
            original = target.read_bytes()
            module = rule["forbid"][0]
            target.write_bytes(original + f"\nimport {module}\n".encode())
            trial.run(f"{guidance.FORBIDDEN} {module}", path=target.name)
            target.write_bytes(original)
