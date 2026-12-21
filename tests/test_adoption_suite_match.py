"""Tests for catalogue-aware suite matching and safe taskfile merging."""

import tomllib

import pytest

from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Options, apply, propose
from slop_guard.adoption.stacks import MANAGERS
from slop_guard.adoption.suite_match import compatible_suite, python_lcov_exporter
from slop_guard.adoption.taskfiles import bind_checks, merge_tasks

UV = MANAGERS["python"]["uv"]
POETRY = MANAGERS["python"]["poetry"]
PNPM = MANAGERS["ts"]["pnpm"]
NPM = MANAGERS["ts"]["npm"]

PY_BASE = [
    "uv",
    "run",
    "--locked",
    "pytest",
    "-q",
    "--cov=src/pkg",
    "--cov-branch",
    "--cov-fail-under=85",
    "--cov-report=term-missing",
    "--cov-report=lcov:{evidence}/coverage.info",
    "--junitxml={evidence}/junit.xml",
]

TS_BASE = [
    "pnpm",
    "exec",
    "vitest",
    "run",
    "--coverage.enabled",
    "--coverage.reporter=lcov",
    "--coverage.reportsDirectory={evidence}",
    "--reporter=default",
    "--reporter=junit",
    "--outputFile.junit={evidence}/junit.xml",
]


def test_python_compatible_suites_and_exporters():
    assert compatible_suite("python", PY_BASE, UV, {}, {})
    assert compatible_suite(
        "python",
        [
            "poetry",
            "run",
            "pytest",
            "-rsx",
            "-r",
            "a",
            "-vv",
            "--quiet",
            "--tb=short",
            "--durations=5",
            "--timeout=15",
            "-n",
            "auto",
            "--numprocesses=2",
            "--cov",
            "--cov-report",
            "lcov:{evidence}/coverage.info",
            "--junitxml",
            "{evidence}/junit.xml",
        ],
        POETRY,
        {},
        {},
    )
    no_lcov_suite = [
        "uv",
        "run",
        "--locked",
        "pytest",
        "--cov=src/pkg",
        "--junitxml={evidence}/junit.xml",
    ]
    assert not compatible_suite("python", no_lcov_suite, UV, {}, {})
    for exporter in (
        [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "coverage",
            "lcov",
            "-o",
            "{evidence}/coverage.info",
        ],
        [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "coverage",
            "lcov",
            "--output",
            "{evidence}/coverage.info",
        ],
        [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "coverage",
            "lcov",
            "--output={evidence}/coverage.info",
        ],
    ):
        assert python_lcov_exporter(exporter, UV)
        assert compatible_suite("python", no_lcov_suite, UV, {"coverage.info": exporter}, {})
    assert not compatible_suite(
        "python",
        PY_BASE,
        UV,
        {"coverage.info": ["uv", "run", "--locked", "python", "scripts/fake_lcov.py"]},
        {},
    )


@pytest.mark.parametrize(
    ("command", "manager"),
    [
        ([], UV),
        (["", "pytest"], UV),
        (["uv", "run", "--locked", "pytest\0"], UV),
        (
            [
                "uv",
                "run",
                "pytest",
                "--cov",
                "--cov-report=lcov:{evidence}/coverage.info",
                "--junitxml={evidence}/junit.xml",
            ],
            UV,
        ),
        (
            [
                "poetry",
                "run",
                "pytest",
                "--cov",
                "--cov-report=lcov:{evidence}/coverage.info",
                "--junitxml={evidence}/junit.xml",
            ],
            UV,
        ),
        (["bash", "-c", "pytest"], UV),
        ([*PY_BASE, "&&", "true"], UV),
        ([*PY_BASE, "--", "tests"], UV),
        ([*PY_BASE, "--no-cov"], UV),
        ([*PY_BASE, "--collect-only"], UV),
        ([*PY_BASE, "--co"], UV),
        ([*PY_BASE, "-k", "fast"], UV),
        ([*PY_BASE, "-kfast"], UV),
        ([*PY_BASE, "-m", "unit"], UV),
        ([*PY_BASE, "-munit"], UV),
        ([*PY_BASE, "--lf"], UV),
        ([*PY_BASE, "--ff"], UV),
        ([*PY_BASE, "--maxfail=1"], UV),
        ([*PY_BASE, "-x"], UV),
        ([*PY_BASE, "-qx"], UV),
        ([*PY_BASE, "-h"], UV),
        ([*PY_BASE, "--version"], UV),
        ([*PY_BASE, "-V"], UV),
        ([*PY_BASE, "-qV"], UV),
        ([*PY_BASE, "--fixtures"], UV),
        ([*PY_BASE, "--setup-only"], UV),
        ([*PY_BASE, "--sw"], UV),
        ([*PY_BASE, "--stepwise"], UV),
        ([*PY_BASE, "-o", "python_files=nothing.py"], UV),
        ([*PY_BASE, "-o", "testpaths=empty"], UV),
        ([*PY_BASE, "-o", "timeout=15"], UV),
        ([*PY_BASE, "-c", "alt.ini"], UV),
        ([*PY_BASE, "--rootdir=other"], UV),
        ([*PY_BASE, "--confcutdir=other"], UV),
        ([*PY_BASE, "--cov-config=other"], UV),
        ([*PY_BASE, "--deselect", "tests/test_a.py::test_x"], UV),
        ([*PY_BASE, "--ignore=tests/test_a.py"], UV),
        ([*PY_BASE, "--pyargs", "pkg"], UV),
        ([*PY_BASE, "tests/test_one.py"], UV),
        ([*PY_BASE, "--unknown-flag"], UV),
        ([*PY_BASE, "-r"], UV),
        ([*PY_BASE, "-r", "!bad"], UV),
        ([*PY_BASE, "-r!bad"], UV),
        ([*PY_BASE, "-"], UV),
        ([*PY_BASE, "--tb=bogus"], UV),
        ([*PY_BASE, "--cov-fail-under=101"], UV),
        ([*PY_BASE, "--durations=abc"], UV),
        ([*PY_BASE, "--timeout=0"], UV),
        ([*PY_BASE, "-n", "0"], UV),
        (
            [
                "uv",
                "run",
                "--locked",
                "pytest",
                "--cov=",
                "--cov-report=lcov:{evidence}/coverage.info",
                "--junitxml={evidence}/junit.xml",
            ],
            UV,
        ),
        ([*PY_BASE, "--junitxml=other.xml"], UV),
        ([*PY_BASE, "--junitxml"], UV),
        ([*PY_BASE, "--cov-report"], UV),
        ([*PY_BASE, "-o"], UV),
        ([*PY_BASE, "-o", "addopts=--no-cov"], UV),
        ([*PY_BASE, "--override-ini=addopts=--no-cov"], UV),
        (
            [
                "uv",
                "run",
                "--locked",
                "pytest",
                "-o",
                "--cov",
                "--cov-report=lcov:{evidence}/coverage.info",
                "--junitxml={evidence}/junit.xml",
            ],
            UV,
        ),
        (
            [
                "uv",
                "run",
                "--locked",
                "pytest",
                "--cov",
                "--cov-report=lcov:{evidence}/coverage.info",
            ],
            UV,
        ),
        (PY_BASE, None),
    ],
)
def test_python_suite_rejections(command, manager):
    assert not compatible_suite("python", command, manager, {}, {})


def test_ts_compatible_suites_and_rejections():
    assert compatible_suite(
        "ts",
        [
            *TS_BASE,
            "--silent",
            "--coverage.provider=v8",
            "--coverage.thresholds.lines=80",
            "--testTimeout=15000",
            "--maxWorkers=2",
        ],
        PNPM,
        {},
        {},
    )
    assert compatible_suite(
        "ts",
        [
            "npm",
            "exec",
            "--offline",
            "--no",
            "--",
            "vitest",
            "run",
            "--coverage",
            "true",
            "--coverage.reporter",
            "lcov",
            "--coverage.reportsDirectory",
            "{evidence}",
            "--reporter",
            "junit",
            "--outputFile.junit",
            "{evidence}/junit.xml",
        ],
        NPM,
        {},
        {},
    )
    npm_script_cmd = [
        "npm",
        "test",
        "--",
        "--coverage.reporter=lcov",
        "--coverage.reportsDirectory={evidence}",
        "--reporter=junit",
        "--outputFile.junit={evidence}/junit.xml",
    ]
    assert compatible_suite("ts", npm_script_cmd, NPM, {}, {"test": "vitest run --coverage"})
    assert not compatible_suite("ts", npm_script_cmd, NPM, {}, {"test": "vitest run"})
    assert compatible_suite(
        "ts", [*npm_script_cmd, "--coverage=true"], NPM, {}, {"test": "vitest run"}
    )
    assert not compatible_suite("ts", npm_script_cmd, NPM, {}, {"test": "node test.js"})
    assert not compatible_suite("ts", TS_BASE, PNPM, {"coverage.info": ["echo"]}, {})
    assert not compatible_suite("rust", TS_BASE, PNPM, {}, {})
    for bad in (
        [*TS_BASE, "--coverage=false"],
        [*TS_BASE, "--coverage.enabled=false"],
        [*TS_BASE, "--coverage.enabled", "false"],
        [*TS_BASE, "--coverage", "false"],
        [*TS_BASE, "--coverage", "src/one.test.ts"],
        [*TS_BASE, "--no-coverage"],
        [*TS_BASE, "--coverage.all=false"],
        [*TS_BASE, "--coverage.include=src/one.ts"],
        [*TS_BASE, "--coverage.exclude=src/**"],
        [*TS_BASE, "--shard=1/4"],
        [*TS_BASE, "--bail=1"],
        [*TS_BASE, "--exclude", "tests/skip.test.ts"],
        [*TS_BASE, "--passWithNoTests"],
        [*TS_BASE, "-t", "only"],
        [*TS_BASE, "--testNamePattern=only"],
        [*TS_BASE, "--changed"],
        [*TS_BASE, "--related", "src/a.ts"],
        [*TS_BASE, "--watch"],
        [*TS_BASE, "--ui"],
        [*TS_BASE, "--config", "vitest.config.ts"],
        [*TS_BASE, "-c", "alt.ts"],
        [*TS_BASE, "--project", "unit"],
        [*TS_BASE, "--dir", "sub"],
        [*TS_BASE, "--root", "sub"],
        [*TS_BASE, "--help"],
        [*TS_BASE, "-h"],
        [*TS_BASE, "--version"],
        [*TS_BASE, "src/one.test.ts"],
        [*TS_BASE, "--unknown-flag"],
        [*TS_BASE, "--coverage.provider=bogus"],
        [*TS_BASE, "--coverage.thresholds.lines=150"],
        [*TS_BASE, "--testTimeout=0"],
        [*TS_BASE, "--", "src"],
        [*TS_BASE, "--config"],
        [*TS_BASE, "--reporter"],
        [*TS_BASE, "--reporter=bad/name"],
        [*TS_BASE, "--coverage.reporter=-bad"],
        [*TS_BASE, "--outputFile.junit=other.xml"],
        ["pnpm", "exec", "vitest", "run", "--coverage", "--reporter=junit"],
    ):
        assert not compatible_suite("ts", bad, PNPM, {}, {})


def test_merge_tasks_preserves_custom_suite_and_inserts_installed_check(tmp_path):
    (tmp_path / "src/pkg").mkdir(parents=True)
    (tmp_path / "src/pkg/__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_pkg.py").write_text(
        "def test_v():\n    assert True\n", encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "pkg"\nversion = "1.0"\n'
        '[project.scripts]\npkg = "pkg:main"\n'
        "[build-system]\nrequires = []\n"
        '[dependency-groups]\ndev = ["pytest", "pytest-cov"]\n',
        encoding="utf-8",
    )
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "coverage"\nversion = "7.14"\n', encoding="utf-8"
    )
    (tmp_path / "verification").mkdir()
    custom_tasks = (
        f"[python]\nsuite = {PY_BASE!r}\n".replace("'", '"')
        + '[python.checks]\n"lint.custom" = ["uv", "run", "--locked", "ruff", "check"]\n'
    )
    (tmp_path / TASKS).write_text(custom_tasks, encoding="utf-8")
    changes = propose(inspect_project(tmp_path), Options(tasks=True))
    assert TASKS in changes.contents
    assert ADAPTER in changes.contents
    merged = tomllib.loads(changes.contents[TASKS])
    assert merged["python"]["suite"] == PY_BASE
    assert merged["python"]["checks"]["lint.custom"] == ["uv", "run", "--locked", "ruff", "check"]
    installed_keys = [k for k in merged["python"]["checks"] if k.startswith("installed.python.")]
    assert len(installed_keys) == 1
    apply(tmp_path, changes, preview=False)
    again = propose(inspect_project(tmp_path), Options(tasks=True))
    assert not again.contents


def test_merge_tasks_creates_missing_checks_section_and_rejects_bad_inputs(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[dependency-groups]\ndev = ["pytest", "pytest-cov"]\n', encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    project = inspect_project(tmp_path)
    no_checks = f"[python]\nsuite = {PY_BASE!r}".replace("'", '"')
    proposed = (
        '[python]\nsuite = ["uv", "run", "--locked", "pytest", "--cov", '
        '"--cov-report=lcov:{evidence}/coverage.info", "--junitxml={evidence}/junit.xml"]\n'
        '[python.checks]\n"installed.python.abc" = ["echo", "ok"]\n'
    )
    ok, merged = merge_tasks(project, no_checks, proposed)
    assert ok
    assert tomllib.loads(merged)["python"]["checks"]["installed.python.abc"] == ["echo", "ok"]
    ok_same, untouched = merge_tasks(project, merged, proposed)
    assert ok_same
    assert untouched == merged
    assert merge_tasks(project, "not = [toml", proposed) == (False, "not = [toml")
    assert merge_tasks(project, 'python = "bad"\n', proposed) == (False, 'python = "bad"\n')
    conflict = (
        f'[python]\nsuite = {PY_BASE!r}\n[python.checks]\n"installed.python.abc" = ["other"]\n'
    ).replace("'", '"')
    assert merge_tasks(project, conflict, proposed) == (False, conflict)
    unmergeable = (f'[python]\nsuite = {PY_BASE!r}\n[python."checks"]\n').replace("'", '"')
    assert merge_tasks(project, unmergeable, proposed) == (False, unmergeable)
    with pytest.raises(ValueError, match="Expected one"):
        bind_checks("[ts]\nsuite = []\n", "python", {"x": ["x"]}, allow_create=True)
    assert TASK_RUNNER[-1] == ADAPTER
