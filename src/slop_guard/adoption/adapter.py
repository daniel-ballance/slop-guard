"""Project-side runner copied by guard adopt --tasks. Run only in an isolated project job."""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

from slop_guard.adoption import noise

TASKS = "verification/guard-tasks.toml"
MAX_REPORT = 8_000_000
_FAST_PREFIXES = (
    "lint.",
    "lock.",
    "boundaries.",
    "local.",
    "adoption.",
    "challenge.",
    "contract.",
)


def valid_argument(value: object) -> bool:
    return isinstance(value, str) and "\0" not in value


def prepare_commands(settings: dict, engine: str) -> list[list[str]]:
    for flag in ("reuse_preparation", "reuse_checks", "always_run_suite"):
        if not isinstance(settings.get(flag, False), bool):
            msg = f"Use true or false for [{engine}] {flag} in {TASKS}."
            raise TypeError(msg)
    if "prepare" not in settings:
        return []
    value = settings["prepare"]
    steps = value if isinstance(value, list) and value and isinstance(value[0], list) else [value]
    for args in steps:
        if (
            not isinstance(args, list)
            or not args
            or not all(valid_argument(s) and "{evidence}" not in s for s in args)
            or not args[0].strip()
        ):
            msg = f"Use [{engine}] prepare with argv or a list of argv and no evidence path."
            raise ValueError(msg)
    return steps


def _record(output: bytes, label: str, phases: ET.Element) -> None:
    elapsed = re.findall(rb"(?m)^Guard preparation (\d+\.\d{6})s$", output)
    if elapsed:
        name = "prepare." + label.split(".", 1)[1]
        ET.SubElement(phases, "property", name=name, value=str(sum(map(float, elapsed))))
    sample = re.search(rb"(?m)^Terminal overhead (\d{1,6}) ms, deadline \d+ ms$", output)
    if sample:
        name = label.split(".")[2] + ".terminal.overhead_ms"
        ET.SubElement(phases, "property", name=name, value=sample[1].decode())


def _execute(
    command: object, folder: Path, label: str, phases: ET.Element, cache: str | None
) -> None:
    if not isinstance(command, list) or not command or not all(map(valid_argument, command)):
        msg = f"Configure a nonempty argument array for {label} in verification/guard-tasks.toml."
        raise ValueError(msg)
    args = [arg.replace("{evidence}", str(folder)) for arg in command]
    if label.endswith(".suite") and label.count(".") == 1:
        with subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        ) as process:
            if process.stdout is None:
                msg = "No suite output stream"
                raise OSError(msg)
            counts = noise.stream(process.stdout)
        if process.returncode:
            raise noise.SuiteFailure(process.returncode, args, counts)
        return
    clean = label.endswith(".check.adoption.ci")
    instrument = ".check.challenge." in label or clean or label.endswith(".check.adoption.terminal")
    feedback = ".check.local.feedback" in label and "verification/check-local" in args
    if not feedback and (not instrument or "verification/check-rules" not in args):
        subprocess.run(args, check=True, stdin=subprocess.DEVNULL)
        return
    env = os.environ.copy()
    env.pop("SLOP_GUARD_PREPARED", None)
    prepared = ".check.challenge." in label or clean
    if cache is not None and prepared and "verification/check-rules" in args:
        env["SLOP_GUARD_PREPARED"] = cache
    with tempfile.TemporaryFile() as output:
        try:
            subprocess.run(args, check=True, stdin=subprocess.DEVNULL, stdout=output, env=env)
        finally:
            output.seek(0)
            prefix = output.read(8192)
            _record(prefix, label, phases)
            sys.stdout.buffer.write(re.sub(rb"(?m)^Guard preparation \d+\.\d{6}s\n", b"", prefix))
            shutil.copyfileobj(output, sys.stdout.buffer)


def _uses_evidence(command: object) -> bool:
    return isinstance(command, list) and any(
        isinstance(arg, str) and "{evidence}" in arg for arg in command
    )


def _is_fast(name: str, command: object) -> bool:
    return (
        name.startswith(_FAST_PREFIXES)
        and name not in {"adoption.ci", "challenge.scripts"}
        and not _uses_evidence(command)
    )


def _partition_checks(
    plan: dict, settings: dict
) -> tuple[list[tuple[str, object]], list[tuple[str, object]], list[tuple[str, object]]]:
    checks = settings.get("checks", {})
    names = plan["checks"]
    ci_key = (
        _shared_key("check.adoption.ci", checks.get("adoption.ci"), settings)
        if "adoption.ci" in names
        else ()
    )
    early: list[tuple[str, object]] = []
    post: list[tuple[str, object]] = []
    ci_group: list[tuple[str, object]] = []
    for name in names:
        phase, command = f"check.{name}", checks.get(name)
        if name == "adoption.ci":
            ci_group.insert(0, (phase, command))
        elif ci_key and _shared_key(phase, command, settings) == ci_key:
            ci_group.append((phase, command))
        elif _is_fast(name, command):
            early.append((phase, command))
        else:
            post.append((phase, command))
    return early, post, ci_group


def _steps(plan: dict, settings: dict) -> Iterator[tuple[str, object]]:
    required = set(plan["reports"])
    steps = prepare_commands(settings, plan["engine"])
    if steps:
        yield "prepare", steps
    if "setup" in settings:
        yield "setup", settings["setup"]
    early, post, ci_group = _partition_checks(plan, settings)
    yield from early
    if "junit.xml" in required or "coverage.info" in required or settings.get("always_run_suite"):
        yield "suite", settings.get("suite")
    if "coverage.info" in required and "coverage.info" in settings.get("reports", {}):
        yield "report.coverage.info", settings["reports"]["coverage.info"]
    yield from post
    yield from ci_group
    for name in sorted(required - {"junit.xml", "coverage.info", "checks.xml"}):
        yield f"report.{name}", settings.get("reports", {}).get(name)


def _suite_lines(folder: Path, phases: ET.Element) -> None:
    report = folder / "coverage.info"
    if not report.is_file() or report.is_symlink() or report.stat().st_size > MAX_REPORT:
        return
    manifest = tomllib.loads(Path("pyproject.toml").read_text())
    scripts = dict(manifest.get("project", {}).get("scripts", {}))
    if Path("poetry.lock").is_file() and not Path("uv.lock").exists():
        legacy = manifest.get("tool", {}).get("poetry", {}).get("scripts", {})
        scripts = {**legacy, **scripts}
    targets = {
        value.split(":")[0].replace(".", "/") + ".py"
        for value in scripts.values()
        if isinstance(value, str)
    }
    records: dict[str, list[int]] = {}
    source = ""
    for line in report.read_text().splitlines():
        if line.startswith("SF:"):
            name = Path(line[3:]).resolve().relative_to(Path.cwd()).as_posix()
            source = name if name.removeprefix("src/") in targets else ""
        elif line == "end_of_record":
            source = ""
        elif source and line.startswith("DA:"):
            number, count, *_ = line[3:].split(",")
            misses = records.setdefault(source, [])
            if int(count) == 0:
                misses.append(int(number))
    if records:
        ET.SubElement(phases, "property", name="suite.cli", value=json.dumps(records))


def run_checks() -> None:
    plan = json.loads(os.environ["SLOP_GUARD_PLAN"])
    folder = Path(os.environ["SLOP_GUARD_EVIDENCE"])
    tasks = tomllib.loads(Path(TASKS).read_text(encoding="utf-8"))
    settings = tasks[plan["engine"]]
    if settings.get("reuse_preparation"):
        with tempfile.TemporaryDirectory(prefix="guard-prepared-") as path:
            _run(plan, folder, settings, str(Path(path).resolve()))
    else:
        _run(plan, folder, settings, None)


def _shared_key(phase: str, command: object, settings: dict) -> tuple[str, ...]:
    if (
        settings.get("reuse_checks")
        and phase.startswith(("check.adoption.", "check.installed."))
        and not phase.endswith(".negative")
        and isinstance(command, list)
        and all(isinstance(a, str) and "{evidence}" not in a for a in command)
    ):
        return tuple(command)
    return ()


def _failure(folder: Path, phase: str, times: dict, phases: ET.Element, exc: Exception) -> None:
    code = exc.returncode if isinstance(exc, subprocess.CalledProcessError) else None
    failure = {"phase": phase, "phase_seconds": times, "exit_code": code}
    if isinstance(exc, noise.SuiteFailure):
        failure["suite_output"] = exc.counts
    failure["preparation"] = {
        p.attrib["name"]: p.attrib["value"]
        for p in phases
        if p.attrib["name"].startswith("prepare.check.")
    }
    with (folder / "failure.json").open("x", encoding="utf-8") as stream:
        json.dump(failure, stream)


def _run(plan: dict, folder: Path, settings: dict, cache: str | None) -> None:
    engine = plan["engine"]
    suite = ET.Element("testsuite", name=engine, tests=str(len(plan["checks"])))
    phases = ET.SubElement(suite, "properties")
    times = {}
    completed = {}
    for phase, command in _steps(plan, settings):
        shared = _shared_key(phase, command, settings)
        if shared in completed:
            name = phase.removeprefix("check.")
            ET.SubElement(suite, "testcase", name=name, time="0")
            ET.SubElement(phases, "property", name="reuse." + name, value=completed[shared])
            continue
        start = time.monotonic()
        try:
            for args in command if phase == "prepare" and isinstance(command, list) else [command]:
                _execute(args, folder, f"{engine}.{phase}", phases, cache)
            if shared:
                completed[shared] = phase.removeprefix("check.")
        except (subprocess.CalledProcessError, ValueError, OSError) as exc:
            times[phase] = round(time.monotonic() - start, 6)
            _failure(folder, phase, times, phases, exc)
            raise
        times[phase] = round(time.monotonic() - start, 6)
        coverage = "coverage.info" in settings.get("reports", {})
        last = "report.coverage.info" if coverage else "suite"
        if phase == last and engine == "python":
            with contextlib.suppress(OSError, KeyError, ValueError, TypeError, AttributeError):
                _suite_lines(folder, phases)
        elapsed = str(times[phase])
        if phase.startswith("check."):
            ET.SubElement(suite, "testcase", name=phase.removeprefix("check."), time=elapsed)
        else:
            ET.SubElement(phases, "property", name=phase, value=elapsed)
    if "checks.xml" in plan["reports"]:
        ET.ElementTree(suite).write(folder / "checks.xml", encoding="utf-8")
    elif times:
        with (folder / "timings.json").open("x", encoding="utf-8") as stream:
            json.dump(times, stream)
