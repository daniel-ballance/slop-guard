"""Regression and negative fixtures for workload overlap detection."""

import json

import pytest
from adoption_fixtures import project

from slop_guard.adoption import inventory, performance, rules, workloads
from slop_guard.adoption.inventory import POLICY, inspect_project

SAME_RUNNER = ["same test runner as full suite"]
BAD_VITEST_PATTERNS = (
    ".*",
    ".",
    ".+",
    "..",
    ".{2}",
    ".{2,}",
    "(?!slow)",
    "(?<!no )price",
    "(?=..)",
    r"\S+",
    r"\w+",
    r"\w\w",
    r"[\s\S]+",
    r"[\w\W]{2}",
    "[ -~]{2}",
    "[^_]",
    "^[^a]",
    r"\D",
    "[A-Za-z]",
    "[a-zA-Z0-9]",
    "a|Z|0",
    r"(price)?\1",
    '".*"',
    "'.*'",
    '"price"',
    "'price'",
    "^^price",
    "price|a",
    "[",
)


def _with_test_roots(tmp_path, raw_roots):
    policy = (
        (tmp_path / POLICY).read_text().replace('test_roots=["tests"]', f"test_roots={raw_roots}")
    )
    (tmp_path / POLICY).write_text(policy)
    return inspect_project(tmp_path)


def _python_project(tmp_path):
    project(tmp_path)
    (tmp_path / "tests/properties").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests/properties/test_lifecycle_properties.py").write_text(
        "def test_prop():\n    assert True\n"
    )
    (tmp_path / "tests/test_session_wal.py").write_text("def test_startup():\n    assert True\n")
    return inspect_project(tmp_path)


def _ts_project(tmp_path):
    manifest = {
        "scripts": {"test": "vitest run"},
        "devDependencies": {"vitest": "3.0.0", "@vitest/coverage-v8": "3.0.0"},
    }
    (tmp_path / "package.json").write_text(json.dumps(manifest))
    (tmp_path / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    (tmp_path / "tests").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests/rates.test.ts").write_text("export const ok = true;\n")
    return inspect_project(tmp_path)


def _probe(capability="properties"):
    return {
        "capability": capability,
        "source": "src/rates.py",
        "current": "PRICE = 42",
        "defect": "PRICE = 43",
        "failure": "wrong price",
    }


def _review_python(candidate, cmd, *, capability="properties", probe=None, times=None):
    key = f"adoption.{capability}"
    plan = {"engine": "python", "checks": [key], "reports": []}
    tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {key: rules.command("python", capability)},
    }
    declared_probe = probe if probe is not None else _probe(capability)
    settings = {
        "checks": {capability: cmd},
        "probe": [] if declared_probe is False else [declared_probe],
    }
    return workloads.review(
        candidate, plan, tasks, settings, times if times is not None else {"suite": 120.0}
    )


def _review_ts(candidate, cmd, *, capability="examples", probed=True):
    key = f"adoption.{capability}"
    plan = {"engine": "ts", "checks": [key], "reports": []}
    tasks = {
        "suite": ["pnpm", "exec", "vitest", "run", "--coverage.enabled"],
        "checks": {key: rules.command("ts", capability)},
    }
    probe = {
        "capability": capability,
        "source": "src/rates.ts",
        "current": "const p = 1;",
        "defect": "const p = 2;",
        "failure": "wrong price",
    }
    settings = {"checks": {capability: cmd}, "probe": [probe] if probed else []}
    return workloads.review(candidate, plan, tasks, settings, {"suite": 20.0})


def test_issue_29_targeted_pytest_probes_emit_no_repeated_work_warning(tmp_path):
    candidate = _python_project(tmp_path)
    plan = {
        "engine": "python",
        "checks": ["adoption.properties", "adoption.safe-io"],
        "reports": [],
    }
    tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {
            "adoption.properties": rules.command("python", "properties"),
            "adoption.safe-io": rules.command("python", "safe-io"),
        },
    }
    settings = {
        "checks": {
            "properties": [
                "uv",
                "run",
                "--locked",
                "pytest",
                "-q",
                "tests/properties/test_lifecycle_properties.py",
            ],
            "safe-io": [
                "uv",
                "run",
                "--locked",
                "pytest",
                "-q",
                "tests/test_session_wal.py",
                "-k",
                "test_startup_is_lazy_and_active_turn_holds_unpinned_wal_until_end",
            ],
        },
        "probe": [_probe("properties"), _probe("safe-io")],
    }
    times = {"suite": 137.67, "check.adoption.properties": 1.50, "check.adoption.safe-io": 1.64}
    assert workloads.review(candidate, plan, tasks, settings, times) == []


@pytest.mark.parametrize(
    "cmd",
    [
        ["pytest", "tests/test_rates.py::TestPricing::test_rate[0]"],
        ["pytest", "tests/properties"],
        ["pytest", "tests/properties/"],
        ["pytest", "./tests/test_rates.py"],
        ["pytest", "-k", "price"],
        ["pytest", "-k", "test_not_empty"],
        ["pytest", "-kprice"],
        ["pytest", "-k=price"],
        ["pytest", "tests", "-k", "price"],
        ["pytest", ".", "-k", "price"],
        ["pytest", "tests/test_rates.py", "-k", "price"],
        ["pytest", "tests/test_rates.py", "-k", "not slow"],
        ["pytest", "-k", "not slow", "-k", "price"],
        ["pytest", "tests/test_rates.py", "-k", "price", "-k", "not slow"],
        ["pytest", "tests/test_rates.py", "--cov"],
        ["pytest", "--cov", "-q", "tests/test_rates.py"],
        ["pytest", "--cov", "src", "tests/test_rates.py"],
        ["pytest", "--cov=src", "tests/test_rates.py"],
        ["pytest", "-m", "slow", "tests/test_rates.py"],
        ["pytest", "-mslow", "tests/test_rates.py"],
        ["pytest", "--no-header", "-qx", "--tb=short", "tests/test_rates.py"],
        ["pytest", "--doctest-modules", "--durations", "5", "tests/test_rates.py"],
        ["pytest", "--", "tests/test_rates.py"],
        ["uv", "run", "--locked", "python", "-m", "pytest", "-q", "tests/test_rates.py"],
    ],
)
def test_targeted_pytest_probe_commands_are_exempt(tmp_path, cmd):
    candidate = _python_project(tmp_path)
    assert _review_python(candidate, cmd) == []


def test_clock_probe_for_performance_is_recognized_as_probe_backed(tmp_path):
    candidate = _python_project(tmp_path)
    clock_probe = {
        "capability": "performance",
        "slow_ms": 50,
        "defect_ms": 500,
        "failure": "budget exceeded",
    }
    rows = _review_python(
        candidate,
        ["pytest", "-q", "tests/test_rates.py"],
        capability="performance",
        probe=clock_probe,
    )
    assert rows == []


@pytest.mark.parametrize(
    "tail",
    [
        ["tests/rates.test.ts"],
        ["-t", "price"],
        ["--testNamePattern=price"],
        ["--testNamePattern", "price"],
        ["-t=price"],
        ["tests", "-t", "price"],
        ["tests/rates.test.ts", "-t", ".*"],
        ["--testNamePattern=^price$"],
        ["--testNamePattern=^calculates price|applies discount$"],
        [
            "--no-color",
            "--globals",
            "--silent=true",
            "--reporter",
            "verbose",
            "--pool=forks",
            "tests/rates.test.ts",
        ],
        ["-t", "price", "--", "extra"],
    ],
)
def test_targeted_vitest_probe_commands_are_exempt(tmp_path, tail):
    candidate = _ts_project(tmp_path)
    assert _review_ts(candidate, ["pnpm", "exec", "vitest", "run", *tail]) == []


@pytest.mark.parametrize(
    "cmd",
    [
        ["pytest"],
        ["pytest", "-q"],
        ["pytest", "tests"],
        ["pytest", "tests/"],
        ["pytest", "./tests/"],
        ["pytest", "."],
        ["pytest", "tests/test_rates.py", "tests"],
        ["pytest", "-m", "slow"],
        ["pytest", "-c", "tests/test_rates.py"],
        ["pytest", "--cov", "tests/test_rates.py"],
        ["pytest", "--rootdir", "tests/test_rates.py"],
        ["pytest", "-k"],
        ["pytest", "-k", ""],
        ["pytest", "-k", "   "],
        ["pytest", "-k="],
        ["pytest", "-k", "not slow"],
        ["pytest", "-k", "price or not price"],
        ["pytest", "tests", "-k", "not slow"],
        ["pytest", "-k", "price", "-k", "not slow"],
        ["pytest", "-k", "price", "-k", "price or not price"],
        ["pytest", "tests", "-k", "price", "-k", "not slow"],
        ["pytest", "--confcutdir", "tests/properties"],
        ["pytest", "-m"],
        ["pytest", "--unknown-flag", "tests/test_rates.py"],
        ["pytest", "--=value", "tests/test_rates.py"],
        ["pytest", "-z", "tests/test_rates.py"],
        ["pytest", "-", "tests/test_rates.py"],
        ["pytest", ""],
        ["pytest", "::test_foo"],
        ["pytest", "tests/test_rates.py::"],
        ["pytest", "tests/properties::test_foo"],
        ["pytest", "/abs/tests/test_rates.py"],
        ["pytest", "../tests/test_rates.py"],
        ["pytest", "tests/nonexistent.py"],
        ["pytest", "src/rates.py"],
        ["pytest", "::test_foo", "-k", "price"],
        ["pytest", "unknown_target", "-k", "price"],
    ],
)
def test_broad_or_ambiguous_pytest_commands_still_warn(tmp_path, cmd):
    candidate = _python_project(tmp_path)
    assert [row["reason"] for row in _review_python(candidate, cmd)] == SAME_RUNNER


@pytest.mark.parametrize(
    "tail",
    [
        [],
        ["tests"],
        ["-t"],
        ["-t", ""],
        ["-t="],
        ["--testNamePattern="],
        ["--config", "tests/rates.test.ts"],
        ["--outputFile", "tests/rates.test.ts"],
        ["--silent", "tests/rates.test.ts"],
        ["--", "tests/rates.test.ts"],
        ["--reporter"],
        ["--unknown", "tests/rates.test.ts"],
        ["-z=foo", "tests/rates.test.ts"],
        ["-t", "price", "-t", ".*"],
        ["-t", ".*", "-t", "price"],
        ["-t", ".*", "--testNamePattern=price"],
        ["--testNamePattern=.*", "-t", "price"],
        ["-t", ".*", "--test-name-pattern=price"],
        ["-t", "price", "--testNamePattern=(?!slow)"],
        ["tests/rates.test.ts", "-t", "price", "-t", "discount"],
        ["tests", "-t", ".*"],
        *(["-t", expr] for expr in BAD_VITEST_PATTERNS),
        *(["--testNamePattern=" + expr] for expr in ("^", "$", "price|")),
    ],
)
def test_broad_or_ambiguous_vitest_commands_still_warn(tmp_path, tail):
    candidate = _ts_project(tmp_path)
    rows = _review_ts(candidate, ["pnpm", "exec", "vitest", "run", *tail])
    assert [row["reason"] for row in rows] == SAME_RUNNER


def test_unprobed_mismatched_and_overridden_checks_still_warn(tmp_path):
    candidate = _python_project(tmp_path)
    targeted = ["pytest", "-q", "tests/test_rates.py"]
    assert [r["reason"] for r in _review_python(candidate, targeted, probe=False)] == SAME_RUNNER
    mismatched = _review_python(
        candidate, targeted, capability="properties", probe=_probe("safe-io")
    )
    assert [r["reason"] for r in mismatched] == SAME_RUNNER
    overridden_tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {"adoption.properties": targeted},
    }
    overridden_plan = {"engine": "python", "checks": ["adoption.properties"], "reports": []}
    settings = {"checks": {"properties": targeted}, "probe": [_probe("properties")]}
    rows = workloads.review(candidate, overridden_plan, overridden_tasks, settings, {"suite": 10.0})
    assert [r["reason"] for r in rows] == SAME_RUNNER
    non_adoption_plan = {"engine": "python", "checks": ["properties"], "reports": []}
    non_adoption_tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {"properties": rules.command("python", "properties")},
    }
    rows = workloads.review(
        candidate, non_adoption_plan, non_adoption_tasks, settings, {"suite": 10.0}
    )
    assert [r["reason"] for r in rows] == SAME_RUNNER


@pytest.mark.parametrize(
    ("raw_roots", "expected", "narrow_warns"),
    [
        ('["tests/"]', ("tests",), False),
        ('["./tests"]', ("tests",), False),
        ('[""]', (), True),
        ('["../outside"]', (), True),
        ('["/abs"]', (), True),
        ('["C:/tests"]', (), True),
    ],
)
def test_normalized_test_roots_canonicalize_and_reject_invalid(
    tmp_path, raw_roots, expected, narrow_warns
):
    project(tmp_path)
    candidate = _with_test_roots(tmp_path, raw_roots)
    assert inventory.roots(candidate, "python", tests=True) == expected
    assert [r["reason"] for r in _review_python(candidate, ["pytest", "tests/"])] == SAME_RUNNER
    narrow = _review_python(candidate, ["pytest", "-q", "tests/test_rates.py"])
    assert ([r["reason"] for r in narrow] if narrow_warns else narrow) == (
        SAME_RUNNER if narrow_warns else []
    )


def test_custom_test_roots_enforced_for_exemptions(tmp_path):
    project(tmp_path)
    (tmp_path / "spec").mkdir()
    (tmp_path / "spec/test_unit.py").write_text("def test_unit():\n    assert True\n")
    candidate = _with_test_roots(tmp_path, '["spec"]')
    assert [r["reason"] for r in _review_python(candidate, ["pytest", "spec/"])] == SAME_RUNNER
    assert _review_python(candidate, ["pytest", "spec/test_unit.py"]) == []


def test_parent_of_nested_test_root_still_warns(tmp_path):
    project(tmp_path)
    (tmp_path / "tests/unit").mkdir(parents=True)
    (tmp_path / "tests/unit/test_core.py").write_text("def test_core():\n    assert True\n")
    candidate = _with_test_roots(tmp_path, '["tests/unit"]')
    assert [r["reason"] for r in _review_python(candidate, ["pytest", "tests"])] == SAME_RUNNER
    assert _review_python(candidate, ["pytest", "tests/unit/test_core.py"]) == []


@pytest.mark.parametrize("roots", ['["tests", "tests/unit"]', '["tests/unit", "tests"]'])
def test_overlapping_test_roots_warn_regardless_of_order(tmp_path, roots):
    project(tmp_path)
    (tmp_path / "tests/unit").mkdir(parents=True)
    (tmp_path / "tests/unit/test_core.py").write_text("def test_core():\n    assert True\n")
    candidate = _with_test_roots(tmp_path, roots)
    assert [r["reason"] for r in _review_python(candidate, ["pytest", "tests/unit"])] == SAME_RUNNER
    assert _review_python(candidate, ["pytest", "tests/unit/test_core.py"]) == []


def test_duplicate_targeted_probes_still_report_same_positive_command(tmp_path):
    candidate = _python_project(tmp_path)
    plan = {
        "engine": "python",
        "checks": ["adoption.properties", "adoption.safe-io"],
        "reports": [],
    }
    tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {
            "adoption.properties": rules.command("python", "properties"),
            "adoption.safe-io": rules.command("python", "safe-io"),
        },
    }
    settings = {
        "checks": {
            "properties": ["uv", "run", "--locked", "pytest", "-q", "tests/test_rates.py"],
            "safe-io": ["pytest", "-q", "tests/test_rates.py"],
        },
        "probe": [_probe("properties"), _probe("safe-io")],
    }
    rows = workloads.review(
        candidate,
        plan,
        tasks,
        settings,
        {"suite": 100.0, "check.adoption.properties": 1.1, "check.adoption.safe-io": 1.2},
    )
    assert rows == [
        {
            "reason": "same positive command",
            "phases": ["check.adoption.properties", "check.adoption.safe-io"],
            "seconds": [1.1, 1.2],
        }
    ]


def test_shared_report_script_still_reported_alongside_exempt_probe(tmp_path):
    candidate = _python_project(tmp_path)
    (tmp_path / "verification/mutate.py").write_text("print('ok')\n")
    (tmp_path / "verification/run.py").write_text(
        "import subprocess, sys\nsubprocess.run([sys.executable, 'verification/mutate.py'])\n"
    )
    candidate = inspect_project(tmp_path)
    plan = {
        "engine": "python",
        "checks": ["adoption.properties", "adoption.mutation"],
        "reports": ["mutation.txt"],
    }
    tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {
            "adoption.properties": rules.command("python", "properties"),
            "adoption.mutation": ["python", "verification/run.py"],
        },
        "reports": {"mutation.txt": ["python", "-I", "verification/mutate.py"]},
    }
    settings = {
        "checks": {"properties": ["pytest", "-q", "tests/test_rates.py"]},
        "probe": [_probe("properties")],
    }
    rows = workloads.review(candidate, plan, tasks, settings, {"suite": 80.0})
    assert rows == [
        {
            "reason": "shared report script verification/mutate.py",
            "phases": ["report.mutation.txt", "check.adoption.mutation"],
            "seconds": [None, None],
        }
    ]


def test_explicit_none_times_sort_cleanly_and_preserve_none(tmp_path):
    candidate = _python_project(tmp_path)
    plan = {
        "engine": "python",
        "checks": ["adoption.properties", "adoption.safe-io"],
        "reports": [],
    }
    tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {
            "adoption.properties": ["pytest"],
            "adoption.safe-io": ["pytest"],
        },
    }
    times = {
        "suite": 6,
        "check.adoption.properties": None,
        "check.adoption.safe-io": 2.5,
    }
    rows = workloads.review(candidate, plan, tasks, {}, times)
    assert rows == [
        {
            "reason": "same test runner as full suite",
            "phases": ["suite", "check.adoption.safe-io"],
            "seconds": [6, 2.5],
        },
        {
            "reason": "same test runner as full suite",
            "phases": ["suite", "check.adoption.properties"],
            "seconds": [6, None],
        },
    ]


def test_unknown_runner_falls_back_conservatively_to_warning(tmp_path, monkeypatch):
    candidate = _python_project(tmp_path)
    monkeypatch.setattr(workloads, "RUNNERS", workloads.RUNNERS | {"nose"})
    plan = {"engine": "python", "checks": ["adoption.properties"], "reports": []}
    tasks = {
        "suite": ["nose"],
        "checks": {"adoption.properties": rules.command("python", "properties")},
    }
    settings = {
        "checks": {"properties": ["nose", "tests/test_rates.py"]},
        "probe": [_probe("properties")],
    }
    rows = workloads.review(candidate, plan, tasks, settings, {"suite": 5.0})
    assert [row["reason"] for row in rows] == ["same test runner as full suite"]


def test_dot_test_root_warns_on_dot_and_exempts_nested_targets(tmp_path):
    project(tmp_path)
    candidate = _with_test_roots(tmp_path, '["."]')
    assert [r["reason"] for r in _review_python(candidate, ["pytest", "."])] == SAME_RUNNER
    assert _review_python(candidate, ["pytest", "tests"]) == []
    assert _review_python(candidate, ["pytest", "tests/test_rates.py"]) == []


def test_double_run_and_options_after_double_dash_still_warn(tmp_path):
    py_candidate = _python_project(tmp_path)
    rows = _review_python(py_candidate, ["pytest", "--", "-k", "price"])
    assert [r["reason"] for r in rows] == SAME_RUNNER
    ts_dir = tmp_path / "ts-app"
    ts_dir.mkdir()
    ts_rows = _review_ts(_ts_project(ts_dir), ["pnpm", "exec", "vitest", "run", "run"])
    assert [r["reason"] for r in ts_rows] == SAME_RUNNER


def test_real_guard_rules_manifest_through_performance_review(tmp_path):
    project(tmp_path)
    (tmp_path / "tests/properties").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests/properties/test_lifecycle_properties.py").write_text(
        "def test_prop():\n    assert True\n"
    )
    (tmp_path / "tests/test_session_wal.py").write_text("def test_startup():\n    assert True\n")
    (tmp_path / rules.MANIFEST).write_text(
        "[python]\n"
        'history = "conventional"\n'
        "duplicate_lines = 8\n\n"
        "[python.checks]\n"
        'properties = ["uv", "run", "--locked", "pytest", "-q",'
        ' "tests/properties/test_lifecycle_properties.py"]\n'
        'safe-io = ["uv", "run", "--locked", "pytest", "-q",'
        ' "tests/test_session_wal.py", "-k",'
        ' "test_startup_is_lazy_and_active_turn_holds_unpinned_wal_until_end"]\n\n'
        "[[python.probe]]\n"
        'capability = "properties"\n'
        'source = "src/rates.py"\n'
        'current = "PRICE = 42"\n'
        'defect = "PRICE = 43"\n'
        'failure = "wrong price"\n\n'
        "[[python.probe]]\n"
        'capability = "safe-io"\n'
        'source = "src/rates.py"\n'
        'current = "PRICE = 42"\n'
        'defect = "PRICE = 43"\n'
        'failure = "wrong price"\n'
    )
    candidate = inspect_project(tmp_path)
    settings = rules.settings_for(candidate, "python")
    assert set(settings["checks"]) == {"properties", "safe-io"}
    plan = {
        "engine": "python",
        "checks": ["adoption.properties", "adoption.safe-io"],
        "reports": [],
    }
    tasks = {
        "suite": ["uv", "run", "--locked", "pytest", "--cov"],
        "checks": {
            "adoption.properties": rules.command("python", "properties"),
            "adoption.safe-io": rules.command("python", "safe-io"),
        },
    }
    phases = {"suite": 137.67, "check.adoption.properties": 1.50, "check.adoption.safe-io": 1.64}
    item = {"ok": True, "plan": plan, "observed": {"checks": {"cases": plan["checks"]}}}
    details, notes, _ = performance._review(candidate, item, {}, tasks, phases)
    assert details["repeated_work"] == []
    assert not any("Review possible repeated work" in note for note in notes)
