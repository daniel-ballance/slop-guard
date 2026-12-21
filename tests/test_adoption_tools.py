"""Project commands take priority over defaults without executing manifest scripts."""

import json
import sys
import tomllib
from pathlib import Path

import pytest
from adoption_fixtures import project, update

from slop_guard.adoption import challenges, provision, replay, rules, toolchains
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.sequence import _recipe
from slop_guard.adoption.setup import POLICY, TASKS, Changes, Options, _runner, propose
from slop_guard.adoption.tool_specs import load_formatters
from slop_guard.adoption.workflow import workflow
from slop_guard.cli import main


def test_tools_belong_to_a_role_and_a_locked_environment(tmp_path):
    (tmp_path / "pyproject.toml").write_text("""[dependency-groups]
dev = [{include-group="quality"}, "pytest", "vitest"]
quality = ["black", "ruff", "mypy", "eslint"]
optional = ["ty", "pytest-cov"]
[tool.uv]
default-groups = ["quality", "dev"]
[tool.ruff.lint]
select = ["E"]
""")
    (tmp_path / "package.json").write_text(
        '{"devDependencies":{"pytest-cov":"1","@vitest/coverage-v8":"1","pyright":"1"},'
        '"peerDependencies":{"prettier":"1"}}'
    )
    for path in ("uv.lock", "pnpm-lock.yaml"):
        (tmp_path / path).touch()
    p = inspect_project(tmp_path)
    assert not any(_runner(p, e, starter=False) for e in p.engines)
    assert not provision._tools(p, "ts")
    checks = provision._tools(p, "python")
    assert checks["adoption.format"][3:] == ["black", "--check", "."]
    assert checks["adoption.types"][3:] == ["mypy", "--show-error-codes", "."]
    assert checks["lint.ruff"][3:] == ["ruff", "check", "--no-fix", "."]
    py = tmp_path / "pyproject.toml"
    py.write_text(
        py.read_text().replace('["quality", "dev"]', '"all"')
        + '\n[tool.ruff.format]\n[tool.mypy]\nfiles = ["src", "tests"]\n'
    )
    p = inspect_project(tmp_path)
    assert _runner(p, "python", starter=False)
    checks = provision._tools(p, "python")
    assert checks["adoption.format"][3] == "ruff"
    assert checks["adoption.types"][3:] == ["mypy", "--show-error-codes"]


def test_ts_reuses_scoped_checks_and_leaves_conflicts_to_the_owner(tmp_path):
    (tmp_path / "biome.jsonc").write_text("{}")
    manifest = tmp_path / "package.json"
    scripts = {
        "check": "pnpm exec biome check src tests",
        "format": "prettier --write .",
        "fix": "eslint --fix .",
    }
    data = {
        "scripts": scripts,
        "prettier": {"semi": False},
        "devDependencies": {"@biomejs/biome": "2", "prettier": "3", "eslint": "9"},
    }
    manifest.write_text(json.dumps(data))
    p = inspect_project(tmp_path)
    row = next(r for r in assess(p, {}) if r["id"] == "format")
    assert row["state"] == "detected"
    assert isinstance(row["sources"], list)
    assert "biome.jsonc" in row["sources"]
    assert "package.json#prettier" in row["sources"]
    commands = provision._tools(p, "ts")
    assert commands == {"adoption.format": ["pnpm", "exec", "biome", "check", "src", "tests"]}
    rules.bind(p, "ts", commands, {})
    assert "challenge.format" in commands
    scripts.update(
        check="biome check . && echo done",
        lint="biome lint src",
        migrate="biome migrate --write",
        audit="eslint --max-warnings 50 src",
    )
    manifest.write_text(json.dumps(data))
    checks = provision._tools(inspect_project(tmp_path), "ts")
    assert checks["adoption.format"][2:] == ["prettier", "--check", "."]
    assert checks["lint.biome"][2:] == ["biome", "lint", "src"]
    scripts.update(check="biome ci .", fmt="prettier --check src")
    manifest.write_text(json.dumps(data))
    p = inspect_project(tmp_path)
    warnings = []
    assert "adoption.format" not in provision._tools(p, "ts", {}, warnings)
    assert "guard-tasks.toml" in str(warnings)
    chosen = {"adoption.format": ["custom"], "lint.team": ["team"]}
    assert provision._tools(p, "ts", chosen, []) == chosen


def test_biome_with_formatting_disabled_keeps_lint_without_claiming_format(tmp_path):
    manifest = tmp_path / "package.json"
    manifest.write_text('{"devDependencies":{"@biomejs/biome":"2"}}')
    config = tmp_path / "biome.jsonc"
    combined = provision._tools(inspect_project(tmp_path), "ts")
    config.write_text('{"formatter":')
    assert provision._tools(inspect_project(tmp_path), "ts") == combined
    assert combined["adoption.format"][2:] == ["biome", "check", "."]
    config.write_text(
        '{"$schema":"https://example.org/", // team choice\n"formatter":{"enabled":false,},}'
    )
    p = inspect_project(tmp_path)
    assert provision._tools(p, "ts") == {"lint.biome": ["pnpm", "exec", "biome", "lint", "."]}
    assert provision._tools(p, "ts", combined, []) == combined
    manifest.write_text(
        '{"devDependencies":{"@biomejs/biome":"2","prettier":"3"},'
        '"scripts":{"check":"biome ci src","fmt":"prettier --check src"}}'
    )
    checks = provision._tools(inspect_project(tmp_path), "ts")
    assert checks["adoption.format"][2:] == ["prettier", "--check", "src"]
    assert checks["lint.biome"][2:] == ["biome", "ci", "src"]


def test_format_probe_respects_scope_and_refuses_write_modes(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/other.ts").touch()
    p = inspect_project(tmp_path)
    check = ["pnpm", "exec", "biome", "ci", "src/ui"]
    with pytest.raises(ValueError, match="scope"):
        toolchains.misformat(p, "ts", tmp_path, check)
    assert not (tmp_path / "src/other.ts").read_text()
    for args in (
        [*check, "--write"],
        [*check, "../src"],
        [*check, "&&", "true"],
        ["pnpm", "exec", "biome", "lint", "."],
        ["pnpm", "exec", "prettier", "--write", "src"],
        ["pnpm", "exec", "oxfmt", "src"],
    ):
        assert not toolchains.diagnostics("ts", args)
    assert not toolchains.diagnostics("python", ["uv", "run", "--locked"])
    with pytest.raises(ValueError, match="format probe"):
        challenges._format(
            challenges.Trial(
                tmp_path, "python", "format", ["uv", "run", "--locked", "ruff", "format", "."]
            ),
            p,
        )


def test_only_tracked_root_configs_enter_new_policy(tmp_path, capsys):
    replay._git(tmp_path, "init")
    (tmp_path / "src").mkdir()
    for name in ("src/rates.py", "src/ruff.toml", "mypy.ini"):
        (tmp_path / name).touch()
    replay._git(tmp_path, "add", ".")
    (tmp_path / "pyrightconfig.json").write_text("{}")
    assert "mypy.ini" in str(propose(inspect_project(tmp_path), Options()).warnings)
    assert main(["init", str(tmp_path)]) == 0
    policy = tomllib.loads((tmp_path / "slop-guard.toml").read_text())["python"]
    allowed = policy["allowed_tool_configs"]
    assert "mypy.ini" in allowed
    assert not {"src/ruff.toml", "pyrightconfig.json"}.intersection(allowed)
    capsys.readouterr()
    assert main(["check", str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert "src/ruff.toml" in output
    assert "pyrightconfig.json" in output


def test_formatter_must_reject_the_edited_file(tmp_path, monkeypatch):
    candidate = project(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setitem(toolchains.PREFIX, "python", [])
    command = ["ruff", "format", "--check", "."]
    challenges.challenge(candidate, "python", "format", command, {})
    (tmp_path / "pyproject.toml").write_text('[tool.ruff]\nexclude = ["src"]\n')
    with pytest.raises(ValueError, match=r"rates\.py"):
        challenges.challenge(candidate, "python", "format", command, {})
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n"


def test_reference_formatters_preserve_locked_commands_and_scope():
    root = Path(__file__).resolve().parents[1]
    for folder, engine, expected in (
        ("reference", "python", "uv run --locked ruff format --check ."),
        ("reference-ts", "ts", "pnpm exec oxfmt --check src tests scripts"),
    ):
        candidate = inspect_project(root / folder)
        checks = provision._tools(candidate, engine)
        assert checks["adoption.format"] == expected.split()
        rules.bind(candidate, engine, checks, {})
        assert checks["challenge.format"] == rules.command(engine, "challenge.format")


def test_formatter_catalogue_rejects_ambiguous_or_malformed_definitions():
    source = Path(toolchains.__file__).with_name("formatters.toml").read_text()
    for invalid in (
        source.replace("version = 1", "version = 2"),
        source.replace('["oxfmt",', '["prettier",'),
        source.replace('["code style issues"]', '[""]'),
        source.replace("check_flags", "write_flags"),
    ):
        with pytest.raises(ValueError, match="format"):
            load_formatters(invalid)


def test_parcelpost_upgrade_preserves_floor_and_requires_a_bound_challenge(tmp_path):
    project(tmp_path)
    update(tmp_path)
    tasks, policy = tmp_path / TASKS, tmp_path / POLICY
    original = '["uv", "run", "--locked", "ruff", "format", "--check", "."]'
    tasks.write_text(tasks.read_text() + f'"adoption.format" = {original}\n')
    policy.write_text(
        policy.read_text().replace("runner=", "min_tests=26\nrunner=")
        + '\n[[python-verification.areas]]\nid="style"\npaths=["."]\nchecks=["adoption.format"]\n'
    )
    before = inspect_project(tmp_path).verification["python"]
    upgraded = update(tmp_path)
    after = upgraded.verification["python"]
    assert after.min_tests == 26
    assert after.areas[:-1] == before.areas
    assert after.areas[-1].checks == ("challenge.format",)
    changes = Changes()
    provision.provision(upgraded, changes)
    assert not changes.contents
    names = ["adoption.format", "challenge.format"]
    report: dict[str, object] = {
        "ok": True,
        "plan": {"checks": names},
        "observed": {"checks": {"cases": names}},
    }
    assert "format" in rules.challenged(upgraded, {"python": report})
    tasks.write_text(tasks.read_text().replace(original, '["team-format"]'))
    custom = inspect_project(tmp_path)
    assert "format" not in rules.challenged(custom, {"python": report})
    assert "[[python.probe]]" in _recipe(custom, "format")


def test_poetry_uses_active_groups_and_literal_ci_scope(tmp_path):
    (tmp_path / "poetry.lock").touch()
    (tmp_path / "pyproject.toml").write_text("""[tool.poetry.extras]
all = ["pydantic"]
[tool.poetry.group.test.dependencies]
pytest = "*"
pytest-cov = "*"
black = "*"
mypy = "*"
[tool.poetry.group.other]
optional = true
[tool.poetry.group.other.dependencies]
ty = "*"
""")
    ci = tmp_path / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text("""jobs:
  test:
    steps:
      - run: poetry install --extras all --with test
      - run: poetry run black --check pkg/
      - run: poetry run mypy pkg/
      - run: poetry run mypy ../other
      - run: poetry run black --check . && true
""")
    p = inspect_project(tmp_path)
    assert "ty" not in p.available["python"]
    assert _runner(p, "python", starter=False)[:3] == ["poetry", "run", "pytest"]
    checks = provision._tools(p, "python")
    assert checks["adoption.format"] == ["poetry", "run", "black", "--check", "pkg/"]
    assert checks["adoption.types"] == ["poetry", "run", "mypy", "--show-error-codes", "pkg/"]
    assert toolchains.type_errors("python", checks["adoption.types"]) == ("arg-type",)
    assert checks["lock.poetry"] == ["poetry", "check", "--lock"]
    assert (
        workflow("a" * 40, p, {"python"}).count("poetry install --no-interaction --extras all") == 1
    )
    (tmp_path / "uv.lock").touch()
    assert not _runner(inspect_project(tmp_path), "python", starter=False)


def test_npm_preserves_pretest_and_scoped_tsc_without_guessing_wrappers(tmp_path):
    (tmp_path / "package-lock.json").touch()
    manifest = tmp_path / "package.json"
    scripts = {
        "pretest": "npm run build",
        "test": "vitest run --coverage",
        "typecheck": "tsc -p tsconfig.test.json",
        "build": "tsc -p tsconfig.build.json",
    }
    deps = dict.fromkeys(["typescript", "vitest", "@vitest/coverage-v8"], "1")
    data = {"scripts": scripts, "devDependencies": deps}
    manifest.write_text(json.dumps(data))
    p = inspect_project(tmp_path)
    suite = _runner(p, "ts", starter=False)
    assert suite[:3] == ["npm", "test", "--"]
    assert "--coverage.enabled" not in suite
    assert "--coverage.reporter=lcov" in suite
    assert provision._tools(p, "ts")["adoption.types"] == (
        ["npm", "exec", "--offline", "--no", "--", "tsc", "-p", "tsconfig.test.json", "--noEmit"]
    )
    ci = workflow("a" * 40, p, {"ts"})
    assert ci.count("npm ci --ignore-scripts") == 1
    assert "pnpm install" not in ci
    scripts.update(test="npm run integration", typecheck="tsc -p ../outside && echo done")
    manifest.write_text(json.dumps(data))
    p = inspect_project(tmp_path)
    assert not _runner(p, "ts", starter=False)
    assert "adoption.types" not in provision._tools(p, "ts")
    (tmp_path / "pnpm-lock.yaml").touch()
    assert inspect_project(tmp_path).manager("ts") is None
    (tmp_path / POLICY).write_text('[ts]\nauthoritative_lockfile="package-lock.json"\n')
    chosen = inspect_project(tmp_path).manager("ts")
    assert chosen is not None
    assert chosen.name == "npm"


def test_preparation_and_stale_lock_use_the_same_isolated_copy(tmp_path, monkeypatch):
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    project(tmp_path)
    (tmp_path / "pdm.lock").touch()
    manifest = tmp_path / "pyproject.toml"
    manifest.write_text(manifest.read_text() + 'dependencies=["parcel-lib==1"]\n')
    tasks = tmp_path / TASKS
    tasks.write_text('[python]\nprepare="wrong"\n[python.checks]\n')
    with pytest.raises(ValueError, match="prepare"):
        update(tmp_path)
    marker = "from pathlib import Path; "
    prepare = [sys.executable, "-c", marker + "Path('ready').touch(exist_ok=False)"]
    tasks.write_text(f"[python]\nprepare={json.dumps(prepare)}\n[python.checks]\n")
    probe = """
[[python.probe]]
capability="supply"
source="pyproject.toml"
current="==1"
defect="==2"
failure="lock is stale"
"""
    (tmp_path / rules.MANIFEST).write_text(probe)
    check = [
        sys.executable,
        "-c",
        marker + "assert Path('ready').exists(); "
        "assert '==1' in Path('pyproject.toml').read_text(), 'lock is stale'",
    ]
    p = inspect_project(tmp_path)
    settings = rules.settings_for(p, "python")
    challenges.challenge(p, "python", "supply", check, settings)
    assert not (tmp_path / "ready").exists()
    assert "==1" in manifest.read_text()
    broken = [sys.executable, "-c", "raise ValueError('lock is stale')"]
    tasks.write_text(f"[python]\nprepare={json.dumps(broken)}\n[python.checks]\n")
    with pytest.raises(ValueError, match="preparation failed"):
        challenges.challenge(p, "python", "supply", check, settings)
