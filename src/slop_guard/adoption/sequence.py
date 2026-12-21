"""Provision once, then derive the next implementation task from replayed evidence."""

import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from slop_guard.adoption import fresh, libraries, rule_review, toolchains
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.automation import LOCAL, REGRESSIONS
from slop_guard.adoption.engines import Reports, run
from slop_guard.adoption.inventory import POLICY, Project, inspect_project, read, table
from slop_guard.adoption.progress import Progress, progress
from slop_guard.adoption.provision import pair, provision
from slop_guard.adoption.replay import independent
from slop_guard.adoption.rules import MANIFEST
from slop_guard.adoption.setup import TASK_RUNNER, TASKS, Changes, Options, apply, propose
from slop_guard.git import rev_parse_commit


@dataclass
class Sequence:
    options: Options
    packages: tuple[str, ...]
    receipts: Path | None
    milestones: list[str] = field(default_factory=list)
    actions: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    reports: Reports = field(default_factory=dict)
    stage: str = "preview"

    def resume(self, root: Path) -> str:
        parts = ["guard", "resume", str(root), "--base", self.options.base]
        for name in self.packages:
            parts.extend(["--package", name])
        if self.receipts is not None:
            parts.extend(["--receipts", str(self.receipts.absolute())])
        return shlex.join(parts)

    def prepare(self, project: Project, *, preview: bool) -> None:
        changes = propose(project, self.options)
        provision(project, changes)
        self.actions = apply(project.root, changes, preview=preview)
        self.warnings = changes.warnings
        if preview:
            self.warnings.append(
                "Execution checks the candidate, runs project code in place, replays in a "
                "clean checkout and raises generated floors to observed test counts."
            )

    def verify(self, project: Project, tip: str) -> int:
        for command in ("check", "verify"):
            self.stage = command
            flags = ["--base", tip]
            if command == "verify":
                flags.append("--full")
            code, self.reports = run(
                project, command, *flags, receipts=self.receipts if command == "verify" else None
            )
            if code:
                return code
            self.milestones.append(command)
        self.stage = "replay"
        code, self.reports = independent(project, tip, self.reports)
        if not code:
            self.milestones.append("replay")
        return code

    def execute(self, project: Project, *, preview: bool) -> tuple[int, Project]:
        if preview:
            self.prepare(project, preview=True)
            return 0, project
        tip = rev_parse_commit(project.root, self.options.base)
        if self.receipts is not None and (
            not self.receipts.is_dir() or self.receipts.resolve().is_relative_to(project.root)
        ):
            msg = "Choose an existing receipt directory outside the project."
            raise ValueError(msg)
        self.prepare(project, preview=False)
        self.milestones.append("provision")
        current = inspect_project(project.root, self.packages)
        code = self.verify(current, tip)
        if not code and (change := floors(current, self.reports)):
            self.actions.extend(apply(current.root, change, preview=False))
            self.milestones.append("raise_floor")
            current = inspect_project(project.root, self.packages)
            code = self.verify(current, tip)
        if not code:
            self.stage = "verified"
        return code, current


def floors(project: Project, reports: Reports) -> Changes | None:
    original = read(project.root, POLICY)
    text = original
    expected = tomllib.loads(text)
    for engine, policy in project.verification.items():
        observed = table(reports[engine].get("observed", {}))
        count = table(observed.get("junit", {})).get("executed")
        if not isinstance(count, int) or count <= policy.min_tests:
            continue
        if policy.runner != tuple(TASK_RUNNER):
            continue
        section = f"{engine}-verification"
        match = re.search(
            rf"(?m)^\[{section}\]\nrunner = .*\nmin_tests = {policy.min_tests}$", text
        )
        if match:
            text = (
                text[: match.start()]
                + match[0].rsplit(" ", 1)[0]
                + f" {count}"
                + text[match.end() :]
            )
            expected[section]["min_tests"] = count
    if text != original and tomllib.loads(text) == expected:
        return Changes({POLICY: text})
    return None


def _format_recipe(project: Project) -> str:
    tasks = tomllib.loads(read(project.root, TASKS))
    steps = []
    for engine in project.engines:
        checks = table(table(tasks.get(engine, {})).get("checks", {}))
        command = checks.get("adoption.format")
        if toolchains.diagnostics(engine, command):
            steps.append(f"Keep [{engine}.checks] and resume to bind challenge.format.")
        else:
            if command is None:
                steps.append(
                    f'Set "adoption.format" in {TASKS} [{engine}.checks] to read-only argv.'
                )
            steps.append(
                f"For a custom command add [[{engine}.probe]] in {MANIFEST} with "
                'capability = "format", source, current, defect and failure.'
            )
    return " ".join(
        [
            *steps,
            "Keep the scope. Verify bad spacing fails on a production file. See ADAPTERS.md.",
        ]
    )


def _recipe(project: Project, key: str) -> str:
    if key in rule_review.RULES:
        return (
            f"In {MANIFEST} under each engine's [python.rationale] or [ts.rationale] add "
            f'{key} = {{ source = "path", evidence = "excerpt", reason = "risk" }}. '
            "Cite a stable public contract or test over a local variable. Explain the risk. "
            "Use a different risk for each rule. Reuse existing checks. "
            + _project_recipe(project, key)
        )
    if MANIFEST not in project.files and key != fresh.KEY:
        return ""
    if key in (fresh.KEY, "format"):
        return fresh.recipe(project) if key == fresh.KEY else _format_recipe(project)
    if key == "types":
        return (
            f'Keep the project scope. Set "adoption.types" in {TASKS} under '
            "[python.checks] or [ts.checks] to the read-only argument array and resume. "
            "Slop Guard probes the actual command in source and test roots."
        )
    special = libraries.recipe(project, key)
    if not special and project.engines == ("python",) and key in {"library", "live"}:
        case = (
            "[[python.api]] with module, function, args, optional kwargs and expected"
            if key == "library"
            else "[[python.cli]] with command, args and stdout or json"
        )
        return (
            f"For a wheel add {case} to {MANIFEST}. Include a successful call with optional "
            "arguments omitted. Assert the documented default result. Keep normal CLI output "
            "and errors covered by the measured suite too. Resume to test the wheel."
        )
    return special or _project_recipe(project, key)


def _probe_recipe(key: str) -> str:
    if key == "feedback":
        return (
            "Prefer a named regression in the existing suite and a feedback probe in "
            "verification/guard-rules.toml. Use a short unique expression or {{id}} to keep "
            "renames harmless. Change a real behavior and require its assertion diagnostic. "
            "Label synthetic cases when there is no incident. See ADAPTERS.md."
        )
    return (
        "Choose inputs that distinguish a plausible defect from the contract. Combine a "
        "boundary crossing with rounding that changes the result. Try both valid endpoints. "
        "Test the first input crossing each threshold. Try the wrong rule and "
        "look for a specific assertion failure. Improve an existing case first. "
        f"Use {MANIFEST} and see ADOPTION.md."
    )


def _project_recipe(project: Project, key: str) -> str:
    if key == "supply":
        return (
            "In verification/guard-rules.toml set checks.supply to the frozen lock command. "
            "Add a supply probe changing one valid dependency request in the manifest only. "
            "Require the specific stale-lock diagnostic. A missing cache or network error fails "
            "the probe. Run pdm lock --check before pdm sync. For Yarn Classic choose a range "
            "including the installed version and require 'Your lockfile needs to be updated'. "
            "See ADAPTERS.md."
        )
    if key == "instructions":
        return (
            f"In {MANIFEST} use [python.instructions] or [ts.instructions] with required "
            "phrases from AGENTS.md and optional max_lines. Include real commands, escalation "
            "and untrusted input. The scanner removes guidance in a disposable check. "
            "Review real agent behavior separately."
        )
    if key in {"composition", "custom-rules"} and project.engines == ("python",):
        return (
            f"For a direct import restriction use [[python.imports]] in {MANIFEST} with "
            f'capability = "{key}", source (one production .py path) and forbid (module names). '
            "The scanner injects a forbidden import. Keep different rules for each capability. "
            f"For other requirements use [python.checks] and a matching probe for {key}."
        )
    if key in {"feedback", "examples", "properties"}:
        return _probe_recipe(key)
    if key in {"terminal", "performance"}:
        method = (
            "Prefer [[python.terminal]] or [[ts.terminal]] with argv, output or contains and "
            "optional exit. Set probe_delay_ms and budget_ms on one successful terminal "
            "case and omit timeout_ms there for an automatic deadline with measured tmux "
            "overhead. This proves "
            "a real slow success and a hang without a source probe. "
            "See ADOPTION.md for live tmux, resize and interrupt_after. "
            "For custom drivers inject {{once}} at entry, away from output formatting. "
            "Keep the real hang, diagnostic, cleanup and passing journeys."
            if key == "terminal"
            else "Prefer budget_ms on one successful terminal case. Omit timeout_ms there "
            "for an automatic deadline. For a separate startup check use [python.startup] or "
            "[ts.startup] with argv, output and budget_ms. No script or probe needed. "
            "For custom budget logic keep unrounded time. Use a probe with slow_ms, defect_ms and "
            "failure. The declared check receives --guard-elapsed-ms=N for those two runs. "
            "Measure real startup normally. Add argv and budget_ms to the performance probe "
            "using the same argv as the terminal case. See ADOPTION.md."
        )
        return (
            f"Use {MANIFEST}. {method} Preserve the startup budget. Before tightening a "
            "terminal deadline prove a slow success "
            "and a specific rejection beyond the same budget. Use slow and defect for real "
            "delays or demonstrate both outcomes in the script pair."
        )
    return (
        f"Prefer {MANIFEST} for an existing command. Declare [python.checks] or [ts.checks] "
        f"and a matching probe for {key} when supported. See ADOPTION.md."
    )


def _task(
    project: Project, rows: list[dict[str, object]], state: Progress
) -> dict[str, object] | None:
    by_id = {row["id"]: row for row in rows}
    for key in ("examples", "properties", "library", "live", *state["actionable"]):
        if key not in state["actionable"]:
            continue
        task = dict(by_id[key])
        task["recipe"] = _recipe(project, key)
        if task.get("reuse"):
            task["recipe"] = (
                f'In {MANIFEST} under [python.rationale] set composition = {{ source = "path", '
                'evidence = "excerpt", reason = "risk", reuse = "local.boundaries" }} '
                "if the verified library-to-CLI import restriction covers the cited risk. "
                "Resume without adding a duplicate imports table, probe or script pair. "
                "For broader protection use a separate composition rule without reuse."
            )
            task.update(files={}, checks=[])
            if key in state["rationale_needed"]:
                task["rationale_needed"] = state["rationale_needed"][key]
            return task
        if key in state["rationale_needed"]:
            task["rationale_needed"] = state["rationale_needed"][key]
            if task["local_control"] or task["state"] in {"verified", "enforced"}:
                return {**task, "files": {}, "checks": []}
        if key == fresh.KEY:
            return {**task, "files": {}, "checks": ["adoption.ci"]}
        if (
            key in {"examples", "feedback"}
            and project.engines == ("python",)
            and LOCAL in project.files
            and REGRESSIONS not in project.files
        ):
            task["recipe"] = (
                "Add the contract test to the measured pytest suite, including CLI output "
                "when shipped. Exercise documented defaults by omitting optional arguments. "
                "For automatic regression replay add [[case]] in "
                "verification/regressions.toml with source, current, defect, test "
                "(tests/test_feature.py::test_result) and failure (assertion substring). "
                "Use a synthetic defect when there is no incident. See ADOPTION.md. "
                + str(task["recipe"])
            )
        return {
            **task,
            "files": {engine: pair(engine, key) for engine in project.engines},
            "checks": [f"adoption.{key}", f"adoption.{key}.negative"],
        }
    return None


def result(project: Project, sequence: Sequence) -> tuple[Progress, dict[str, object] | None]:
    replay = sequence.reports if sequence.stage == "verified" else {}
    rows = assess(project, replay)
    state = progress(project, rows, replay)
    if sequence.stage != "verified":
        return state, None
    task = _task(project, rows, state)
    if task is not None:
        sequence.stage = "implement"
    elif state["complete"]:
        sequence.stage = "complete"
    elif any(not item["verified"] for item in state["interfaces"]):
        sequence.stage = "interfaces"
    else:
        sequence.stage = "external"
    return state, task


def guidance(stage: str, resume: str, task: dict[str, object] | None) -> list[str]:
    if stage == "complete":
        return ["Selected evidence complete. Confirm hosted enforcement separately."]
    if stage == "external":
        return ["Only external decisions remain. Report each outstanding dependency."]
    lines = [f"Resume  {resume}"]
    if task is not None:
        if task.get("recipe"):
            lines.append(str(task["recipe"]))
        files = table(task["files"])
        lines.extend(
            f"Script alternative  {engine}  {paths[0]} and {paths[1]}"
            for engine, paths in files.items()
            if isinstance(paths, tuple)
        )
        if not task.get("reuse"):
            lines.append(
                "Assert the real outcome and a specific known failure. Resume to require and "
                "replay both checks. Continue through every local task."
            )
    elif stage != "preview":
        lines.append(f"Fix the {stage} failure before continuing adoption.")
    return lines
