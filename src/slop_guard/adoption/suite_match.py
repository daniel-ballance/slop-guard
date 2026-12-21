"""Catalogue-aware validation of custom measured test suite commands."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from slop_guard.adoption.adapter import valid_argument
from slop_guard.adoption.stacks import SUITES, Manager

_MAX_PERCENT = 100
_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PYTEST_REPORT_CHARS_RE = re.compile(r"^[fEsxXpwaAN]+$")
_PYTEST_SAFE_SHORT = frozenset("qvsl")
_PYTEST_SAFE_FLAGS = frozenset(
    {
        "--quiet",
        "--verbose",
        "--no-header",
        "--no-summary",
        "--showlocals",
        "--full-trace",
        "--strict-markers",
        "--strict-config",
        "--strict",
        "--cov-branch",
    }
)
_PYTEST_ENUM_OPTS: dict[str, frozenset[str]] = {
    "--tb": frozenset({"auto", "long", "short", "line", "native", "no"}),
    "--show-capture": frozenset({"no", "stdout", "stderr", "log", "all"}),
    "--capture": frozenset({"fd", "sys", "no", "tee-sys"}),
    "--color": frozenset({"yes", "no", "auto"}),
    "--dist": frozenset({"load", "loadscope", "loadfile", "loadgroup", "worksteal", "no"}),
    "--cov-context": frozenset({"test"}),
}
_VITEST_SAFE_FLAGS = frozenset(
    {
        "--silent",
        "--no-color",
        "--color",
        "--hideSkippedTests",
        "--printConsoleTrace",
        "--disableConsoleIntercept",
    }
)
_VITEST_ENUM_OPTS: dict[str, frozenset[str]] = {
    "--coverage.provider": frozenset({"v8", "istanbul"}),
}


@dataclass
class _PytestState:
    has_cov: bool = False
    has_lcov: bool = False
    junit: list[str] = field(default_factory=list)


@dataclass
class _VitestState:
    has_cov: bool = False
    has_lcov: bool = False
    has_junit_reporter: bool = False
    cov_dirs: list[str] = field(default_factory=list)
    junit: list[str] = field(default_factory=list)


def _opt_value(args: list[str], index: int, flag: str) -> tuple[str | None, int]:
    arg = args[index]
    if arg == flag:
        return (args[index + 1], index + 2) if index + 1 < len(args) else (None, -1)
    if arg.startswith(flag + "="):
        return arg.split("=", 1)[1], index + 1
    return None, index


def _valid_percent(value: str) -> bool:
    return bool(_NUMBER_RE.fullmatch(value)) and 0 <= float(value) <= _MAX_PERCENT


def _valid_positive_int(value: str) -> bool:
    return value.isdigit() and int(value) > 0


def _valid_positive_number(value: str) -> bool:
    return bool(_NUMBER_RE.fullmatch(value)) and float(value) > 0


def _valid_workers(value: str) -> bool:
    return value in {"auto", "logical"} or _valid_positive_int(value)


_PYTEST_NUMERIC_OPTS: tuple[tuple[str, Callable[[str], bool]], ...] = (
    ("--cov-fail-under", _valid_percent),
    ("--durations", str.isdigit),
    ("--timeout", _valid_positive_number),
    ("-n", _valid_workers),
    ("--numprocesses", _valid_workers),
)
_VITEST_NUMERIC_OPTS: tuple[tuple[str, Callable[[str], bool]], ...] = (
    ("--coverage.thresholds.lines", _valid_percent),
    ("--coverage.thresholds.statements", _valid_percent),
    ("--coverage.thresholds.branches", _valid_percent),
    ("--coverage.thresholds.functions", _valid_percent),
    ("--testTimeout", _valid_positive_int),
    ("--hookTimeout", _valid_positive_int),
    ("--maxWorkers", _valid_positive_int),
    ("--minWorkers", _valid_positive_int),
    ("--maxConcurrency", _valid_positive_int),
)


def _match_enum(args: list[str], index: int, allowed: dict[str, frozenset[str]]) -> int:
    for flag, choices in allowed.items():
        val, next_i = _opt_value(args, index, flag)
        if next_i != index:
            return next_i if next_i >= 0 and val in choices else -1
    return index


def _match_numeric(
    args: list[str], index: int, validators: tuple[tuple[str, Callable[[str], bool]], ...]
) -> int:
    for flag, check in validators:
        val, next_i = _opt_value(args, index, flag)
        if next_i != index:
            return next_i if next_i >= 0 and val is not None and check(val) else -1
    return index


def python_lcov_exporter(command: object, manager: Manager) -> bool:
    """Return True if command is a recognized locked coverage LCOV exporter."""
    base = [*manager.prefix, "python", "-m", "coverage", "lcov"]
    return command in (
        [*base, "-o", "{evidence}/coverage.info"],
        [*base, "--output", "{evidence}/coverage.info"],
        [*base, "--output={evidence}/coverage.info"],
    )


def _step_python_outputs(args: list[str], index: int, state: _PytestState) -> int | None:
    junit_val, next_i = _opt_value(args, index, "--junitxml")
    if next_i != index:
        if next_i < 0 or junit_val is None or not junit_val.strip() or junit_val.startswith("-"):
            return None
        state.junit.append(junit_val)
        return next_i
    cov_val, next_i = _opt_value(args, index, "--cov-report")
    if next_i != index:
        if next_i < 0 or cov_val is None or not cov_val.strip() or cov_val.startswith("-"):
            return None
        state.has_lcov = state.has_lcov or cov_val == "lcov:{evidence}/coverage.info"
        return next_i
    return index


def _step_python_short(args: list[str], index: int) -> int | None:
    arg = args[index]
    if arg == "-r":
        if index + 1 < len(args) and _PYTEST_REPORT_CHARS_RE.fullmatch(args[index + 1]):
            return index + 2
        return None
    if arg.startswith("-r") and _PYTEST_REPORT_CHARS_RE.fullmatch(arg[2:]):
        return index + 1
    if arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
        return index + 1 if set(arg[1:]) <= _PYTEST_SAFE_SHORT else None
    return None


def _step_python_cov(arg: str, index: int, state: _PytestState) -> int | None:
    if arg == "--cov":
        state.has_cov = True
        return index + 1
    if arg.startswith("--cov="):
        val = arg.split("=", 1)[1]
        if not val.strip() or val.startswith("-"):
            return None
        state.has_cov = True
        return index + 1
    return index


def _step_python(args: list[str], index: int, state: _PytestState) -> int | None:
    cov_i = _step_python_cov(args[index], index, state)
    if cov_i is None or cov_i != index:
        return cov_i
    if args[index] in _PYTEST_SAFE_FLAGS:
        return index + 1
    next_i = _step_python_outputs(args, index, state)
    if next_i is None or next_i != index:
        return next_i
    for matched_i in (
        _match_enum(args, index, _PYTEST_ENUM_OPTS),
        _match_numeric(args, index, _PYTEST_NUMERIC_OPTS),
    ):
        if matched_i != index:
            return matched_i if matched_i >= 0 else None
    return _step_python_short(args, index)


def _match_python(command: list[str], manager: Manager, reports: dict[str, object]) -> bool:
    prefix = [*manager.prefix, "pytest"]
    if command[: len(prefix)] != prefix:
        return False
    args = command[len(prefix) :]
    state = _PytestState()
    index = 0
    while index < len(args):
        next_i = _step_python(args, index, state)
        if next_i is None:
            return False
        index = next_i
    if not state.has_cov or not state.junit or set(state.junit) != {"{evidence}/junit.xml"}:
        return False
    if "coverage.info" in reports:
        return python_lcov_exporter(reports["coverage.info"], manager)
    return state.has_lcov


def _ts_args(
    command: list[str], manager: Manager, scripts: dict[str, object]
) -> tuple[list[str], bool] | None:
    suite = SUITES["ts"][0]
    direct = [*manager.prefix, *suite.script]
    if command[: len(direct)] == direct:
        return command[len(direct) :], False
    if manager.test_script and command[: len(manager.test_script)] == list(manager.test_script):
        simple = " ".join(suite.script)
        test_script = scripts.get("test")
        if test_script == simple:
            return command[len(manager.test_script) :], False
        if suite.coverage_alias and test_script == f"{simple} {suite.coverage_alias}":
            return command[len(manager.test_script) :], True
    return None


def _record_ts_output(state: _VitestState, kind: str, value: str) -> bool:
    if not value.strip() or value.startswith("-"):
        return False
    if kind in {"lcov", "reporter"} and not _SAFE_TOKEN_RE.fullmatch(value):
        return False
    if kind == "lcov":
        state.has_lcov = state.has_lcov or value == "lcov"
    elif kind == "dir":
        state.cov_dirs.append(value)
    elif kind == "reporter":
        state.has_junit_reporter = state.has_junit_reporter or value == "junit"
    else:
        state.junit.append(value)
    return True


def _step_ts_outputs(args: list[str], index: int, state: _VitestState) -> int | None:
    for flag, kind in (
        ("--coverage.reporter", "lcov"),
        ("--coverage.reportsDirectory", "dir"),
        ("--reporter", "reporter"),
        ("--outputFile.junit", "junit"),
    ):
        val, next_i = _opt_value(args, index, flag)
        if next_i != index:
            if next_i < 0 or val is None or not _record_ts_output(state, kind, val):
                return None
            return next_i
    return index


def _step_ts_coverage_flag(args: list[str], index: int, state: _VitestState) -> int | None:
    arg = args[index]
    if arg in {"--coverage=true", "--coverage.enabled=true"}:
        state.has_cov = True
        return index + 1
    if arg in {"--coverage", "--coverage.enabled"}:
        if index + 1 < len(args) and not args[index + 1].startswith("-"):
            if args[index + 1] == "true":
                state.has_cov = True
                return index + 2
            return None
        state.has_cov = True
        return index + 1
    return index


def _step_ts(args: list[str], index: int, state: _VitestState) -> int | None:
    cov_i = _step_ts_coverage_flag(args, index, state)
    if cov_i is None or cov_i != index:
        return cov_i
    if args[index] in _VITEST_SAFE_FLAGS:
        return index + 1
    out_i = _step_ts_outputs(args, index, state)
    if out_i is None or out_i != index:
        return out_i
    for matched_i in (
        _match_enum(args, index, _VITEST_ENUM_OPTS),
        _match_numeric(args, index, _VITEST_NUMERIC_OPTS),
    ):
        if matched_i != index:
            return matched_i if matched_i >= 0 else None
    return None


def _match_ts(
    command: list[str],
    manager: Manager,
    reports: dict[str, object],
    scripts: dict[str, object],
) -> bool:
    if "coverage.info" in reports:
        return False
    parsed = _ts_args(command, manager, scripts)
    if parsed is None:
        return False
    args, inherited_cov = parsed
    state = _VitestState(has_cov=inherited_cov)
    index = 0
    while index < len(args):
        next_i = _step_ts(args, index, state)
        if next_i is None:
            return False
        index = next_i
    return (
        state.has_cov
        and state.has_lcov
        and state.has_junit_reporter
        and bool(state.cov_dirs)
        and set(state.cov_dirs) == {"{evidence}"}
        and bool(state.junit)
        and set(state.junit) == {"{evidence}/junit.xml"}
    )


def compatible_suite(
    engine: str,
    command: object,
    manager: Manager | None,
    reports: dict[str, object],
    scripts: dict[str, object],
) -> bool:
    """Return True if command is a compatible locked measured suite for engine."""
    if manager is None or not isinstance(command, list) or not command:
        return False
    if not all(valid_argument(arg) for arg in command) or not command[0].strip():
        return False
    if engine == "python":
        return _match_python(command, manager, reports)
    if engine == "ts":
        return _match_ts(command, manager, reports, scripts)
    return False
