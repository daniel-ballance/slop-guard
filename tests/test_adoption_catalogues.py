"""Packaged adapter tables reject inconsistent rows and select tools conservatively."""

import json
from dataclasses import replace

import pytest

from slop_guard.adoption import costs, invocations, noise, stacks, workloads
from slop_guard.adoption.catalogue import packaged
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.tool_specs import (
    FORMATTERS,
    TYPE_CHECKERS,
    load_formatters,
    load_types,
)

POETRY = stacks.MANAGERS["python"]["poetry"]
NPM = stacks.MANAGERS["ts"]["npm"]


@pytest.mark.parametrize(
    ("old", "new", "name"),
    [
        ('prefix = ["uv", "run", "--locked"]', 'prefix = ["pip", "run"]', "uv"),
        ('lock = "poetry.lock"', 'lock = "uv.lock"', "poetry"),
        ('lock = "pnpm-lock.yaml"', 'lock = "../pnpm-lock.yaml"', "pnpm"),
        ('create = ["poetry", "lock"]', 'create = ["uv", "lock"]', "poetry"),
    ],
)
def test_manager_rows_must_name_their_own_binary_and_a_distinct_lock(old, new, name):
    source = packaged("managers")
    assert old in source
    with pytest.raises(ValueError, match=f"Inconsistent package manager '{name}'"):
        stacks.load_managers(source.replace(old, new))


@pytest.mark.parametrize(
    ("old", "new", "package"),
    [
        ("--junitxml={evidence}/junit.xml", "--junitxml=report.xml", "pytest"),
        ("--coverage.reporter=lcov", "--coverage.reporter=html", "vitest"),
        ('script = ["vitest", "run"]', 'script = ["vitest", "watch"]', "vitest"),
    ],
)
def test_suite_rows_must_emit_junit_and_lcov_into_the_evidence_folder(old, new, package):
    source = packaged("suites")
    assert old in source
    with pytest.raises(ValueError, match=f"Expected JUnit and LCOV output for '{package}'"):
        stacks.load_suites(source.replace(old, new))


def test_node_manager_selection_refuses_unsupported_and_conflicting_locks():
    assert stacks.select("ts", {"yarn.lock", "package.json"}, {}, {}) is None
    assert stacks.select("ts", {"bun.lock", "pnpm-lock.yaml"}, {}, {}) is None
    declared = {"packageManager": "npm@10.9.0"}
    assert stacks.select("ts", set(), declared, {}) == NPM
    assert stacks.select("ts", {"package-lock.json"}, declared, {}) == NPM
    assert stacks.select("ts", {"pnpm-lock.yaml"}, declared, {}) is None
    assert stacks.select("ts", set(), {"packageManager": "yarn@4.1.0"}, {}) is None
    assert stacks.select("ts", set(), {"packageManager": ""}, {}) == stacks.DEFAULTS["ts"]


def test_poetry_extra_is_kept_only_when_every_install_agrees_on_a_declared_one():
    manifest = {"tool": {"poetry": {"extras": {"postgres": ["psycopg"]}}}}
    extra = ("poetry", "install", "--extras", "postgres")
    chosen = stacks.poetry_environment(POETRY, manifest, {extra, ("poetry", "run", "pytest")})
    assert chosen.install == (*POETRY.install, "--extras", "postgres")
    assert chosen.prepare == chosen.install
    assert stacks.poetry_environment(POETRY, manifest, {("poetry", "run", "pytest")}) == POETRY
    plain = ("poetry", "install", "--no-root")
    assert stacks.poetry_environment(POETRY, manifest, {extra, plain}) == POETRY
    other = ("poetry", "install", "--extras", "mysql", "--with", "dev")
    assert stacks.poetry_environment(POETRY, manifest, {extra, other}) == POETRY
    assert stacks.poetry_environment(POETRY, manifest, {other}) == POETRY
    optional = {"project": {"optional-dependencies": {"mysql": ["pymysql"]}}}
    assert stacks.poetry_environment(POETRY, optional, {other}).install[-2:] == (
        "--extras",
        "mysql",
    )


def test_scoped_commands_keep_the_catalogue_mode_and_literal_paths_only():
    mypy = TYPE_CHECKERS["python"]["mypy"]
    assert mypy.scoped(("mypy", "--show-error-codes", "src", "tests")) == (
        "mypy",
        "--show-error-codes",
        "src",
        "tests",
    )
    assert mypy.scoped(("mypy", "src")) == ("mypy", "--show-error-codes", "src")
    assert mypy.scoped(("mypy", "--show-error-codes")) == ()
    assert mypy.scoped(("mypy", "../other")) == ()
    assert TYPE_CHECKERS["python"]["ty"].scoped(("ty", "check", "src")) == ()


def test_formatters_accept_only_their_own_read_only_invocations():
    ruff = FORMATTERS["python"]["ruff"]
    assert ruff.accepts(("ruff", "format", "--check", "src"))
    assert not ruff.accepts(())
    assert not ruff.accepts(("black", "--check", "."))
    assert not ruff.accepts(("ruff", "format", "src"))
    biome = FORMATTERS["ts"]["biome"]
    assert biome.accepts(("biome", "ci", "src", "--error-on-warnings"))
    assert not biome.accepts(("biome",))
    assert not biome.accepts(("biome", "migrate", "src"))
    assert not FORMATTERS["ts"]["prettier"].accepts(("prettier", "--write", "src"))


def test_type_checker_scripts_need_the_catalogue_flags_and_one_literal_project():
    tsc = TYPE_CHECKERS["ts"]["tsc"]
    assert tsc.script(("tsc", "--noEmit"), typecheck=False) == ("tsc", "--noEmit")
    leading = ("tsc", "--noEmit", "-p", "tsconfig.build.json")
    assert tsc.script(leading, typecheck=False) == leading
    trailing = ("tsc", "--project", "tsconfig.json", "--noEmit")
    assert tsc.script(trailing, typecheck=False) == trailing
    bare = ("tsc", "-p", "tsconfig.json")
    assert tsc.script(bare, typecheck=False) == ()
    assert tsc.script(bare, typecheck=True) == (*bare, "--noEmit")
    assert tsc.script(("tsc", "--noEmit", "--watch", "src"), typecheck=False) == ()
    assert tsc.script(("npx", "tsc", "--noEmit"), typecheck=False) == ()
    ty = TYPE_CHECKERS["python"]["ty"]
    assert ty.script(("ty", "check", "src"), typecheck=True) == ()


def test_type_checker_catalogue_rejects_shared_binaries_and_flagless_projects():
    source = packaged("type_checkers")
    for old, new, package in (
        ('command = ["pyright"]', 'command = ["ty"]', "pyright"),
        ('command = ["tsc", "--noEmit"]', 'command = ["tsc"]', "typescript"),
    ):
        assert old in source
        with pytest.raises(
            ValueError, match=f"Inconsistent type checker definition for '{package}'"
        ):
            load_types(source.replace(old, new))


@pytest.mark.parametrize(
    ("old", "new", "engine", "package"),
    [
        (
            'flags = ["--error-on-warnings"]',
            'flags = ["error-on-warnings"]',
            "ts",
            "@biomejs/biome",
        ),
        ('combined = ["check", "ci"]', 'combined = ["check", "lint"]', "ts", "@biomejs/biome"),
        ('enabled = "formatter.enabled"\n', "", "ts", "@biomejs/biome"),
        ('command = ["black", "--check", "."]', 'command = ["black"]', "python", "black"),
        ('check_flags = ["--check", "-c"]\n', "", "ts", "prettier"),
    ],
)
def test_formatter_rows_must_be_internally_consistent(old, new, engine, package):
    source = packaged("formatters")
    assert old in source
    message = f"Inconsistent {engine} formatter definition for '{package}'"
    with pytest.raises(ValueError, match=message):
        load_formatters(source.replace(old, new))


def test_runner_prefix_and_its_flags_are_removed_before_naming_a_command():
    locked = ["uv", "run", "--locked", "-q", "--", "pytest", "tests"]
    assert invocations.invocation(locked) == ["pytest", "tests"]
    assert invocations.invocation(["uv", "run", "--frozen", "--no-sync", "ruff"]) == ["ruff"]
    assert invocations.invocation(["uv", "run", "--locked", "--quiet"]) == []
    assert invocations.invocation(["uv", "run", "--with", "rich", "pytest"]) == []
    assert invocations.identity(["uv", "run", "--locked", "-q", "python", "-m", "pytest"]) == (
        "pytest",
    )


def test_standalone_timings_keep_known_phases_with_valid_durations():
    plan = {"reports": ["mutation.txt"]}
    raw = json.dumps(
        {
            "prepare": 1,
            "suite": "2.5",
            "setup": "nan",
            "report.mutation.txt": 0.25,
            "report.other.txt": 4,
            "check.custom": 9,
        }
    )
    assert costs.standalone(raw, plan) == {
        "prepare": 1.0,
        "suite": 2.5,
        "report.mutation.txt": 0.25,
    }
    assert costs.standalone("{", plan) == {}
    assert costs.standalone("[1, 2]", plan) == {}
    assert costs.standalone("[" * 100_000, plan) == {}


def test_report_phases_are_grouped_apart_from_the_suite_and_checks():
    phases = {"suite": 2.0, "report.mutation.txt": 0.5, "report.api.json": 0.25, "check.lint": 1.0}
    groups = costs.breakdown(phases, 5.0, {})
    assert groups == {
        "suite": 2.0,
        "reports": 0.75,
        "checks": 1.0,
        "unattributed": 1.25,
        "verification_overhead": 3.0,
    }
    assert costs.summary(groups) == [
        "  Suite 2.000s · verification overhead 3.000s",
        "  Runner breakdown  checks 1.000s · reports 0.750s · unattributed 1.250s",
    ]


def test_suite_output_summary_is_empty_without_measurements():
    assert noise.summary({}) == []
    assert noise.summary({"noise": {}}) == []
    counted = {"noise": {"output_bytes": 70000, "junit_failures": 3}}
    assert noise.summary(counted) == ["  Suite output  70000 bytes · 3 JUnit failures"]


def test_a_package_test_script_counts_as_the_same_runner_as_a_direct_check(tmp_path):
    manifest = {
        "scripts": {"test": "vitest run"},
        "devDependencies": {"vitest": "3.0.0", "@vitest/coverage-v8": "3.0.0"},
    }
    (tmp_path / "package.json").write_text(json.dumps(manifest))
    (tmp_path / "package-lock.json").write_text("{}")
    candidate = inspect_project(tmp_path)
    spec = stacks.measured("ts", candidate.available["ts"])
    assert spec is not None
    suite = spec.run(NPM, manifest["scripts"])
    assert suite[:4] == ["npm", "test", "--", "--coverage.enabled"]
    direct = [*NPM.prefix, "vitest", "run", "tests/rates.test.ts"]
    plan = {"engine": "ts", "checks": ["adoption.examples"], "reports": []}
    tasks = {"suite": suite, "checks": {"adoption.examples": direct}}
    rows = workloads.review(candidate, plan, tasks, {}, {"suite": 6})
    assert rows == [
        {
            "reason": "same test runner as full suite",
            "phases": ["suite", "check.adoption.examples"],
            "seconds": [6, None],
        }
    ]
    assert not workloads.review(candidate, plan, tasks, {}, {})
    other = {**tasks, "suite": [*suite, "--bail"]}
    assert not workloads.review(candidate, plan, other, {}, {"suite": 6})
    assert spec.run(replace(NPM, test_script=()), manifest["scripts"])[:2] == ["npm", "exec"]
