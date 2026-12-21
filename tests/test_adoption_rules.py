"""Prove that weak commands and unrelated failures do not satisfy the adoption checks."""

import json
import shutil
import sys
import tomllib

import pytest
from adoption_fixtures import CHECK, GOOD, PROBE, project, update

from slop_guard.adoption import challenges, provision, replay, rule_runner, rules, static
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.inventory import inspect_project, sources
from slop_guard.adoption.sequence import _recipe
from slop_guard.adoption.setup import TASKS, Changes


def test_passing_output_cannot_prove_a_defect(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    echo = [*GOOD[:-1], "print('wrong price'); " + CHECK[-1]]
    manifest.write_text(PROBE + "[python.checks]\nexamples=" + json.dumps(echo))
    candidate = update(tmp_path)
    with monkeypatch.context() as env:
        env.setenv("SLOP_GUARD_CHALLENGE", "examples")
        rule_runner.execute(candidate, "python", "examples")
        assert "wrong price" in capsys.readouterr().err
    with pytest.raises(ValueError, match="passing control already prints"):
        rule_runner.execute(candidate, "python", "challenge.examples")


def test_challenge_real_commands(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    project(tmp_path)
    manifest = tmp_path / rules.MANIFEST
    manifest.write_text(PROBE + "[python.checks]\nexamples=" + json.dumps(CHECK))
    candidate = update(tmp_path)
    commands = tomllib.loads((tmp_path / TASKS).read_text())["python"]["checks"]
    for name in [
        "history",
        "duplication",
        "examples",
        "challenge.examples",
        "challenge.static",
        "challenge.history",
        "challenge.duplication",
    ]:
        rule_runner.execute(candidate, "python", name)
    assert (tmp_path / "src/rates.py").read_text() == "PRICE = 42\n"
    assert not (tmp_path / "waivers.toml").exists()
    assert replay._git(tmp_path, "log", "--format=%s") == b"initial\n"
    assert not (tmp_path / "src/guard_left.py").exists()
    with pytest.raises(ValueError, match=r"adoption\.types"):
        challenges.challenge(candidate, "python", "types", GOOD, {})
    binary = shutil.which("ty")
    assert binary is not None
    ty = [binary, "check"]
    challenges.challenge(candidate, "python", "types", ty, {})
    with pytest.raises(ValueError, match=r"test_rates\.py"):
        challenges.challenge(candidate, "python", "types", [*ty, "src"], {})
    with pytest.raises(ValueError, match="rejection"):
        challenges.challenge(candidate, "python", "history", GOOD, {})
    with pytest.raises(ValueError, match="rejection"):
        challenges.challenge(candidate, "python", "duplication", GOOD, {})
    with pytest.raises(ValueError, match="Missing declared"):
        challenges.challenge(candidate, "python", "examples", GOOD, {})
    names = list(commands)
    report: dict[str, object] = {
        "ok": True,
        "plan": {"checks": names, "tests": []},
        "observed": {"checks": {"cases": names}},
    }
    reports = {"python": report}
    assert set(rules.challenged(candidate, reports)) == {
        "examples",
        "shape",
        "exceptions",
        "history",
        "duplication",
    }
    names.remove("challenge.history")
    rows = {r["id"]: r for r in assess(candidate, reports)}
    assert not rows["history"]["challenged"]
    assert rows["history"]["state"] == "configured"
    assert rows["examples"]["local_control"] == "Specific project defect rejected."
    names.remove("challenge.examples")
    rows = {r["id"]: r for r in assess(candidate, reports)}
    assert rows["examples"]["state"] == "configured"
    (tmp_path / rules.BRIDGE).write_text("pass\n")
    assert not rules.challenged(candidate, reports)
    changes = Changes()
    provision.provision(candidate, changes)
    assert "Cannot attest" in str(changes.warnings)


def test_challenge_validation(tmp_path, monkeypatch):
    candidate = project(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    manifest = tmp_path / rules.MANIFEST
    for text in (
        "[bad]",
        "[python]\nnope=1",
        "[python]\nduplicate_lines=2",
        "[python]\nhistory='all'",
        "[python.checks]\nother=[]",
        PROBE.replace("43", "42"),
        PROBE.replace("src/", "../"),
        PROBE + 'slow = "PRICE = 41"',
        PROBE.replace("examples", "terminal") + 'slow = "PRICE = 42"',
    ):
        manifest.write_text(text)
        with pytest.raises(ValueError, match=r".+"):
            rules.settings_for(candidate, "python")
    manifest.write_text("[python]\nprobe=0")
    with pytest.raises(TypeError, match="array"):
        rules.settings_for(candidate, "python")
    manifest.write_text(PROBE)
    with pytest.raises(ValueError, match=r"No adoption\.examples"):
        rules.bind(candidate, "python", {}, {})
    manifest.write_text("[python.checks]\ntypes=['example']")
    with pytest.raises(ValueError, match="Reconcile"):
        rules.bind(candidate, "python", {}, {"adoption.types": ["existing"]})
    manifest.write_text("[python]\n[[python.api]]\n[[python.cli]]")
    assert {"contract.live", "contract.library"} <= set(
        tomllib.loads((update(tmp_path).root / TASKS).read_text())["python"]["checks"]
    )
    assert "python.api" in _recipe(candidate, "library")
    assert "python.cli" in _recipe(candidate, "live")
    assert "required" in _recipe(candidate, "instructions")
    assert "matching probe" in _recipe(candidate, "worker")
    assert "rounding" in _recipe(candidate, "examples")
    assert "matching probe for composition" in _recipe(candidate, "composition")
    assert "[[python.terminal]]" in _recipe(candidate, "terminal")
    assert "{{once}}" in _recipe(candidate, "terminal")
    assert "slow_ms" in _recipe(candidate, "performance")
    assert "adoption.types" in _recipe(candidate, "types")
    monkeypatch.setattr(sys, "argv", ["guard-rules", "python", "unknown"])
    assert rule_runner.main() == 1
    monkeypatch.setattr(sys, "argv", ["guard-rules", "python", "history"])
    assert rule_runner.main() == 0
    monkeypatch.setattr(sys, "argv", ["guard-rules", "python", "challenge.examples"])
    manifest.write_text(PROBE.replace("PRICE = 42", "PRICE = 41"))
    (tmp_path / TASKS).write_text("[python.checks]\n'adoption.examples'=['python']")
    assert rule_runner.main() == 81
    manifest.write_text(
        PROBE
        + "[python.checks]\nexamples="
        + json.dumps([*GOOD[:-1], "raise SystemExit('bad quote')"])
    )
    with pytest.raises(ValueError, match="bad quote"):
        rule_runner.execute(candidate, "python", "examples")
    with pytest.raises(ValueError, match="invalid engine"):
        rule_runner.execute(candidate, "ts", "history")
    (tmp_path / TASKS).write_text("[python.checks]\n'adoption.types'=[]")
    with pytest.raises(ValueError, match="Invalid positive"):
        rule_runner.execute(candidate, "python", "challenge.types")
    manifest.unlink()
    assert not _recipe(inspect_project(tmp_path), "examples")


def test_bad_diagnostics_and_wrong_targets(tmp_path):
    candidate = project(tmp_path)
    trial = challenges.Trial(tmp_path, "python", "examples", GOOD)
    crash = [*GOOD[:-1], "raise RuntimeError('unrelated')"]
    with pytest.raises(ValueError, match="expected a pass"):
        challenges.Trial(tmp_path, "python", "live", crash).run()
    with pytest.raises(ValueError, match="unrelated"):
        challenges.Trial(tmp_path, "python", "live", crash).run("specific failure")
    probe = tomllib.loads(PROBE)["python"]["probe"][0]
    for name in ("verification/guard-tasks.toml", "absent.py"):
        with pytest.raises(ValueError, match="outside verification"):
            trial.edit(candidate, {**probe, "source": name})
    with pytest.raises(ValueError, match=r"absent.*current and defect"):
        trial.edit(candidate, {**probe, "current": "absent"})
    wrong_file = [*CHECK[:-1], CHECK[-1].replace("wrong price", "bad format in other_rates.py")]
    with pytest.raises(ValueError, match=r"rates\.py"):
        challenges.Trial(tmp_path, "python", "format", wrong_file).edit(
            candidate, {**probe, "failure": "bad format"}
        )
    (tmp_path / "src/guard_left.py").touch()
    with pytest.raises(ValueError, match="Reserved"):
        trial.duplicates(candidate, 8)
    candidate.policy["python"]["source_roots"] = []
    candidate.policy["python"]["test_roots"] = []
    with pytest.raises(ValueError, match="No production"):
        trial.duplicates(candidate, 8)
    with pytest.raises(ValueError, match="No source"):
        trial.types(candidate)
    with pytest.raises(ValueError, match="No sources"):
        rule_runner.duplicates(candidate, "python", 8)
    candidate.policy["python"]["source_roots"] = "invalid"
    with pytest.raises(TypeError):
        sources(candidate, "python")


def test_real_history_and_small_duplicate_lines(tmp_path, monkeypatch):
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    project(tmp_path)
    for msg in ("oops", "fix(cli): correct rounding"):
        replay._git(
            tmp_path,
            "-c",
            "user.name=A",
            "-c",
            "user.email=a@example.org",
            "commit",
            "--allow-empty",
            "-m",
            msg,
        )
    with pytest.raises(ValueError, match="oops"):
        rule_runner.history(tmp_path, "conventional")
    rule_runner.history(tmp_path, "conventional-title")
    for name in ("left", "right"):
        (tmp_path / f"src/{name}.py").write_text(
            f"def {name}(n):\n" + "".join(f"    n += {i}\n" for i in range(12))
        )
    with pytest.raises(ValueError, match="Duplicate 8-line"):
        rule_runner.duplicates(inspect_project(tmp_path), "python", 8)


def test_simulated_ts_and_unrelated_static_failures(tmp_path, monkeypatch):
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    with pytest.raises(ValueError, match="require Git"):
        challenges.challenge(inspect_project(tmp_path), "python", "types", GOOD, {})
    project(tmp_path)
    (tmp_path / "src/price.ts").write_text("export const price = 1;\n")
    (tmp_path / "pnpm-lock.yaml").touch()
    current = inspect_project(tmp_path)
    seen = []
    monkeypatch.setattr(
        challenges.Trial, "run", lambda self, *args, **_kwargs: seen.append((self.command, args))
    )
    challenges.challenge(current, "ts", "types", GOOD, {})
    assert "TS2345" in str(seen)
    assert "--offline" in str(seen)
    assert "export function" in challenges.block("ts", "alpha", 8, 1)
    monkeypatch.setattr(static, "invoke", lambda *_: (1, {}))
    with pytest.raises(ValueError, match="passing control"):
        static.static_challenge(tmp_path, current, "main")
    monkeypatch.setattr(static, "invoke", lambda *_: (0, {}))
    current.policy["python"]["max_function_loc"] = 10001
    with pytest.raises(ValueError, match="function size"):
        static.static_challenge(tmp_path, current, "main")
    current.policy["python"]["source_roots"] = []
    with pytest.raises(ValueError, match="No Python"):
        static.static_challenge(tmp_path, current, "main")
    current.policy["python"].update(source_roots=["src"], max_function_loc=60)
    with pytest.raises(ValueError, match="did not reject"):
        static.static_challenge(tmp_path, current, "main")
    probe = replay._gate_probes({"reports": {"mutation.txt": "check: killed"}})
    assert probe[-1][1] == "[mutmut-score-below-threshold]"
    assert "survived" in probe[-1][0]["reports"]["mutation.txt"]


def test_typescript_static_challenge_injects_a_suppression_and_an_expired_waiver(
    tmp_path, monkeypatch
):
    project(tmp_path)
    (tmp_path / "src/types.d.ts").write_text("export type Minutes = number;\n")
    (tmp_path / "src/price.ts").write_text("export const price = 1;\n")
    current = inspect_project(tmp_path)
    current.policy["ts"] = {"source_roots": ["src"], "max_function_loc": 5}
    calls = []

    def check(engine, root, *args):
        calls.append(engine)
        if len(calls) == 1:
            return 0, {}
        rows = [("waivers.toml", "waiver-expired"), ("src/price.ts", "max-function-loc")]
        rows.append(("src/price.ts", "no-inline-suppression"))
        return 1, {"violations": [{"path": path, "rule": rule} for path, rule in rows]}

    monkeypatch.setattr(static, "invoke", check)
    static.static_challenge(tmp_path, current, "main", "ts")
    assert calls == ["ts", "ts"]
    text = (tmp_path / "src/price.ts").read_text()
    assert "@ts-expect-error" in text
    assert text.count("total = total + 1;") == 5
    assert 'rule = "no-inline-suppression"' in (tmp_path / "waivers.toml").read_text()
    assert (tmp_path / "src/types.d.ts").read_text() == "export type Minutes = number;\n"
    calls.clear()
    monkeypatch.setattr(static, "invoke", lambda *_: (len(calls.append(1) or calls) - 1, {}))
    with pytest.raises(ValueError, match="did not reject"):
        static.static_challenge(tmp_path, current, "main", "ts")
    current.policy["ts"]["source_roots"] = []
    monkeypatch.setattr(static, "invoke", lambda *_: (0, {}))
    with pytest.raises(ValueError, match="No TypeScript production file"):
        static.static_challenge(tmp_path, current, "main", "ts")


def test_typescript_projects_get_the_static_challenge_instead_of_script_pairs(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    project(tmp_path)
    (tmp_path / "src/price.ts").write_text("export const price = 1;\n")
    policy = tmp_path / "slop-guard.toml"
    (tmp_path / "package.json").write_text('{"name": "parcel", "private": true}\n')
    runner = policy.read_text().split("runner=", 1)[1].split("\n", 1)[0]
    policy.write_text(
        policy.read_text()
        + f"[ts-verification]\nrunner={runner}\n"
        + '[ts]\nsource_roots=["src"]\nmax_function_loc=60\n'
    )
    tasks = tmp_path / TASKS
    tasks.write_text(tasks.read_text() + "[ts]\n[ts.checks]\n")
    candidate = update(tmp_path)
    checks = tomllib.loads((tmp_path / TASKS).read_text())
    assert checks["ts"]["checks"]["challenge.static"] == rules.command("ts", "challenge.static")
    assert checks["python"]["checks"]["challenge.static"] == rules.command(
        "python", "challenge.static"
    )
    assert "ts" in candidate.engines


def test_deadline_challenge_requires_both_sides_of_budget(tmp_path):
    candidate = project(tmp_path)
    path = tmp_path / "src/rates.py"
    original = path.read_text()
    probe = PROBE.replace("examples", "terminal") + 'slow = "PRICE = 42.5"'
    (tmp_path / rules.MANIFEST).write_text(probe)
    case = rules.settings_for(candidate, "python")["probe"][0]
    command = [*CHECK[:-1], CHECK[-1].replace("==42", "<43")]
    challenges.Trial(tmp_path, "python", "terminal", command).edit(candidate, case)
    trial = challenges.Trial(tmp_path, "python", "terminal", CHECK)
    with pytest.raises(ValueError, match="Slow valid control failed"):
        trial.edit(candidate, case)
    assert path.read_text() == original
    echo = {**case, "slow": "PRICE = 42; print('wrong price')"}
    with pytest.raises(ValueError, match=r"slow control.*already prints"):
        trial.edit(candidate, echo)
    assert path.read_text() == original


def test_builtin_guidance_and_import_limits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLOP_GUARD_SCANNER_PYTHON", sys.executable)
    monkeypatch.delenv("SLOP_GUARD_PLAN", raising=False)
    project(tmp_path)
    source = tmp_path / "src/parcel/rates.py"
    source.parent.mkdir()
    source.write_text("from . import client\n")
    guide = tmp_path / "AGENTS.md"
    guide.write_text("Run tests. Escalate unsupported changes.")
    manifest = tmp_path / rules.MANIFEST
    text = """
[python.instructions]
required = ["Run tests", "Escalate"]
max_lines = 1
[[python.imports]]
capability = "composition"
source = "src/parcel/rates.py"
forbid = ["parcel.cli"]
[[python.imports]]
capability = "custom-rules"
source = "src/parcel/rates.py"
forbid = ["urllib", "subprocess"]
"""
    manifest.write_text(text)
    candidate = update(tmp_path)
    for key in ("composition", "instructions", "custom-rules"):
        rule_runner.execute(candidate, "python", "challenge." + key)
    assert "Escalate" in guide.read_text()
    assert source.read_text() == "from . import client\n"
    guide.write_text("Run tests\nEscalate")
    with pytest.raises(ValueError, match="Shorten"):
        rule_runner.execute(candidate, "python", "instructions")
    guide.write_text("Run tests")
    with pytest.raises(ValueError, match="Escalate"):
        rule_runner.execute(candidate, "python", "instructions")
    for code in ("from . import cli", "from parcel.cli import go", "import parcel.cli as c"):
        source.write_text(code)
        with pytest.raises(ValueError, match="Forbidden import"):
            rule_runner.execute(candidate, "python", "composition")
    source.write_text("import urllib.request")
    with pytest.raises(ValueError, match="Forbidden import"):
        rule_runner.execute(candidate, "python", "custom-rules")
    for bad in ("forbid = []", 'forbid = ["bad;code"]', 'forbid = ["a..b"]'):
        manifest.write_text(text.replace('forbid = ["parcel.cli"]', bad))
        with pytest.raises(ValueError, match="forbid"):
            rules.settings_for(candidate, "python")
    manifest.write_text(text)
    source.write_text("from . import")
    with pytest.raises(ValueError, match="Cannot check imports"):
        rule_runner.execute(candidate, "python", "composition")
    source.write_text("from . import cli")
    (source.parent / "__init__.py").touch()
    candidate.policy["python"]["source_roots"] = ["src/parcel"]
    with pytest.raises(ValueError, match="Forbidden import"):
        rule_runner.execute(candidate, "python", "composition")
    manifest.write_text(text.replace("src/parcel/rates.py", "tests/test_rates.py"))
    with pytest.raises(ValueError, match="production"):
        rule_runner.execute(candidate, "python", "composition")
    for invalid in (
        text.replace("max_lines = 1", "max_lines = 0"),
        "[python]\nimports=[]",
        text.replace('"urllib"', '"parcel.cli"'),
    ):
        manifest.write_text(invalid)
        with pytest.raises(ValueError, match=r"max_lines|imports|Duplicate"):
            rules.settings_for(candidate, "python")
