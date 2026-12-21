"""Verify local vs full adoption completion, deferred guidance and --require-local."""

import json
import sys

import pytest
from adoption_fixtures import justify
from adoption_fixtures import project as new_project

from slop_guard.adoption import rule_review, rules
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.cli import main
from slop_guard.adoption.engines import Reports
from slop_guard.adoption.interfaces import distributions
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.progress import EXTERNAL, progress, summary
from slop_guard.adoption.sequence import Sequence
from slop_guard.adoption.setup import Options, apply, propose

CHALLENGED = dict.fromkeys(("types", "history", "duplication", "ci"), "tested")
TS_RATIONALE = (
    "[ts.rationale]\n"
    'composition={source="package.json", evidence="name", '
    'reason="Keep TypeScript runtime entry points separate from tooling"}\n'
    'custom-rules={source="package.json", evidence="version", '
    'reason="Keep the npm package version contract explicit"}\n'
)
SCRIPT_META = (
    '[project.scripts]\nparcel = "parcel.cli:main"\n[build-system]\nrequires = []\n'
    '[dependency-groups]\ndev = ["pytest", "pytest-cov"]\n'
)


def _reports_for(project, *, exclude=(), extra=(), ok=True):
    selected = [
        str(r["id"]) for r in assess(project, {}) if r["selected"] and r["id"] != "inventory"
    ]
    checks = [*("adoption." + key for key in selected if key not in exclude), *extra]
    return {
        engine: {
            "ok": ok,
            "plan": {"checks": list(checks), "tests": []},
            "observed": {"checks": {"cases": list(checks)}},
        }
        for engine in project.engines
    }


def _make_repo(root, *, mixed=False, scripted=False, packages=()):
    (root / "pyproject.toml").write_text(
        '[project]\nname="parcel"\nversion="1.0"\n' + (SCRIPT_META if scripted else "")
    )
    if scripted:
        (root / "src/parcel").mkdir(parents=True)
        (root / "src/parcel/__init__.py").touch()
        (root / "tests").mkdir()
        (root / "tests/test_cli.py").touch()
        (root / "uv.lock").write_text('[[package]]\nname="coverage"\nversion="7.14"\n')
    if mixed:
        (root / "package.json").write_text('{"name": "parcel-ts", "version": "1.0.0"}')
    justify(root)
    if mixed:
        manifest = root / rules.MANIFEST
        manifest.write_text(manifest.read_text() + TS_RATIONALE)
    return inspect_project(root, packages)


def _call_json(capsys, argv, expected):
    code = main([*argv, "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == expected, data
    return data


def _summary_text(project, reports):
    state = progress(project, assess(project, reports), reports)
    return state, "\n".join(summary(state))


def _flags(state):
    return (state["replay_passed"], state["local_complete"], state["complete"])


def test_progress_empty_and_mixed_engine_replay_matrix(tmp_path):
    empty = inspect_project(tmp_path / "empty")
    assert _flags(progress(empty, assess(empty, {}), {})) == (False, False, False)
    mixed_root = tmp_path / "mixed"
    mixed_root.mkdir()
    project = _make_repo(mixed_root, mixed=True)
    base = _reports_for(project, exclude=set(EXTERNAL))
    assert _flags(progress(project, assess(project, base), base)) == (True, True, False)
    for variant in (
        {"python": base["python"]},
        {"python": base["python"], "ts": {**base["ts"], "ok": False}},
        {"python": base["python"], "ts": {**base["ts"], "ok": "yes"}},
        {"python": base["python"], "ts": {**base["ts"], "ok": 1}},
    ):
        assert _flags(progress(project, assess(project, variant), variant)) == (False, False, False)


def test_summary_external_only_grammar_and_unprobed_advisory(tmp_path):
    project = _make_repo(tmp_path)
    reports = _reports_for(project, exclude=set(EXTERNAL), extra=("adoption.live.negative",))
    state, text = _summary_text(project, reports)
    assert (state["local_complete"], state["complete"]) == (True, False)
    assert (state["actionable"], state["rationale_needed"]) == ([], {})
    assert "live" in state["unprobed_checks"]
    assert "Local adoption complete (0 actionable tasks remaining)." in text
    assert "Full adoption  incomplete" in text
    assert "complete for selected" not in text
    assert "Continue the remaining adoption work" not in text
    assert "Project pairs without scanner challenges" in text
    assert "external/owner controls cannot be verified from repository files." in text
    assert "There is no in-repo approval file. Confirm out of band; see ADOPTION.md." in text
    for reason in state["blocked"].values():
        assert reason in text

    _, one_text = _summary_text(project, _reports_for(project, exclude={"ownership"}))
    assert "1 external/owner control cannot be verified from repository files." in one_text

    _, one_act_text = _summary_text(project, _reports_for(project, exclude={"live"}))
    assert "1 capability pending" in one_act_text
    assert "Configured checks passed. Continue the remaining adoption work." in one_act_text
    assert "Deferred" not in one_act_text
    assert "approval file" not in one_act_text

    _, two_act_text = _summary_text(project, _reports_for(project, exclude={"live", "ci"}))
    assert "2 capabilities pending" in two_act_text

    _, no_replay_text = _summary_text(project, {})
    assert "Local adoption unconfirmed. Full replay is required." in no_replay_text
    assert "There is no in-repo approval file." in no_replay_text
    assert "Local adoption complete" not in no_replay_text
    assert "Configured checks passed" not in no_replay_text


def test_formal_model_and_conformance_dependency_and_rationale_checks(tmp_path):
    assert set(rule_review.RULES).isdisjoint(EXTERNAL)
    project = _make_repo(tmp_path, packages=("formal",))
    blocked_model = _reports_for(project, exclude={"model", "conformance"})
    state, rendered = _summary_text(project, blocked_model)
    assert (state["local_complete"], state["complete"], state["actionable"]) == (True, False, [])
    assert "conformance" in state["pending"]
    assert "conformance" in state["blocked"]
    assert (
        "1 external/owner control cannot be verified from repository files "
        "(1 waiting on owner approval)."
    ) in rendered

    cleared, _ = _summary_text(project, _reports_for(project, exclude={"conformance"}))
    assert (cleared["local_complete"], cleared["complete"]) == (False, False)
    assert "conformance" in cleared["actionable"]
    assert "conformance" not in cleared["blocked"]

    manifest = tmp_path / rules.MANIFEST
    stale = (
        "[python.rationale]\n"
        'composition={source="pyproject.toml", evidence="NONE", reason="Unique risk one"}\n'
        'custom-rules={source="pyproject.toml", evidence="name", reason="Unique risk two"}\n'
    )
    duplicate = (
        "[python.rationale]\n"
        'composition={source="pyproject.toml", evidence="[project]", reason="Same reason"}\n'
        'custom-rules={source="pyproject.toml", evidence="name", reason="Same reason"}\n'
    )
    for broken in ("", stale, duplicate):
        manifest.write_text(broken)
        reloaded = inspect_project(tmp_path, ("formal",))
        bad = progress(reloaded, assess(reloaded, blocked_model), blocked_model)
        assert bad["rationale_needed"]
        assert (bad["local_complete"], bad["complete"]) == (False, False)


def test_cli_status_audit_flags_and_help(tmp_path, capsys, monkeypatch):
    project = _make_repo(tmp_path)
    active: Reports = _reports_for(project, exclude=set(EXTERNAL))
    monkeypatch.setattr("slop_guard.adoption.cli.run", lambda *_a, **_kw: (0, active))
    monkeypatch.setattr("slop_guard.adoption.cli.probe_receipts", lambda *_a, **_kw: None)

    replayed_status = _call_json(capsys, ["status", str(tmp_path), "--base", "main"], 0)
    assert replayed_status["adoption"]["local_complete"] is True
    assert replayed_status["adoption"]["complete"] is False
    bare_status = _call_json(capsys, ["status", str(tmp_path)], 0)
    assert bare_status["adoption"]["replay_passed"] is False
    assert bare_status["adoption"]["local_complete"] is False

    for flags, expected in (
        ([], 0),
        (["--require-local"], 0),
        (["--require-complete"], 1),
        (["--require-local", "--require-complete"], 1),
        (["--require-complete", "--require-local"], 1),
    ):
        data = _call_json(capsys, ["audit", str(tmp_path), "--base", "main", *flags], expected)
        assert data["ok"] is (expected == 0)
        assert data["schema_version"] == 1
        assert data["adoption"] == replayed_status["adoption"]

    assert main(["status", str(tmp_path), "--base", "main"]) == 0
    status_out = capsys.readouterr().out
    assert main(["audit", str(tmp_path), "--base", "main"]) == 0
    assert capsys.readouterr().out == status_out

    active = _reports_for(project)
    full = _call_json(
        capsys,
        ["audit", str(tmp_path), "--base", "main", "--require-local", "--require-complete"],
        0,
    )
    assert full["adoption"]["complete"] is True
    assert full["adoption"]["local_complete"] is True

    for rejected in (
        ["status", str(tmp_path), "--require-local"],
        ["resume", str(tmp_path), "--require-local"],
    ):
        assert main(rejected) == 2
        capsys.readouterr()

    with pytest.raises(SystemExit) as help_exit:
        main(["audit", "--help"])
    assert help_exit.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "--require-complete" in help_text
    assert "--require-local" in help_text
    assert "Deferred owner and external decisions are not checked." in help_text


def test_cli_require_local_negative_cases_and_exit_code_2(tmp_path, capsys, monkeypatch):
    root = tmp_path / "app"
    root.mkdir()
    apply(root, propose(_make_repo(root, scripted=True), Options()), preview=False)
    project = inspect_project(root)
    shipped = distributions(project)["python"].check
    monkeypatch.setattr("slop_guard.adoption.assessment.challenged", lambda *_: CHALLENGED)
    monkeypatch.setattr("slop_guard.adoption.cli.probe_receipts", lambda *_a, **_kw: None)

    def _run_audit(reports, *, code=0, extra=()):
        monkeypatch.setattr("slop_guard.adoption.cli.run", lambda *_a, **_kw: (code, reports))
        return main(["audit", str(root), "--base", "main", "--require-local", *extra])

    assert _run_audit(_reports_for(project, exclude={"live"})) == 1
    capsys.readouterr()

    assert _run_audit(_reports_for(project)) == 1
    out_zero = capsys.readouterr().out
    assert "Verify the remaining shipped interfaces." in out_zero
    assert "Deferred" not in out_zero

    assert _run_audit(_reports_for(project, exclude=set(EXTERNAL))) == 1
    assert "Verify the remaining shipped interfaces." in capsys.readouterr().out

    verified_iface = _reports_for(project, exclude=set(EXTERNAL), extra=(shipped,))
    (root / rules.MANIFEST).write_text("")
    assert _run_audit(verified_iface) == 1
    capsys.readouterr()
    justify(root)

    formal_project = inspect_project(root, ("formal",))
    cleared_model = _reports_for(formal_project, exclude={"conformance"}, extra=(shipped,))
    assert _run_audit(cleared_model, extra=("--package", "formal")) == 1
    capsys.readouterr()

    assert _run_audit(verified_iface, code=2) == 2
    capsys.readouterr()

    def _fake_execute(self, current, *, preview=False):
        self.stage = "verified"
        self.milestones = ["check", "verify", "replay"]
        self.reports = verified_iface
        return 0, current

    monkeypatch.setattr(Sequence, "execute", _fake_execute)
    assert main(["resume", str(root), "--base", "main"]) == 0
    resume_out = capsys.readouterr().out
    assert "Local adoption complete (0 actionable tasks remaining)." in resume_out
    assert "Milestones  check > verify > replay" in resume_out
    assert "Report each deferred item and identify who can resolve it." in resume_out
    assert "Only external decisions remain" not in resume_out
    assert "Continue the remaining adoption work" not in resume_out


def test_cli_require_local_mixed_failure_and_empty_exit_2(tmp_path, capsys, monkeypatch):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert main(["audit", str(empty_dir), "--require-local"]) == 2
    capsys.readouterr()

    mixed_dir = tmp_path / "mixed"
    mixed_dir.mkdir()
    mixed = _make_repo(mixed_dir, mixed=True)
    mixed_reports = _reports_for(mixed, exclude=set(EXTERNAL))
    mixed_reports["ts"]["ok"] = False
    monkeypatch.setattr("slop_guard.adoption.cli.run", lambda *_a, **_kw: (0, mixed_reports))
    monkeypatch.setattr("slop_guard.adoption.cli.probe_receipts", lambda *_a, **_kw: None)
    assert main(["audit", str(mixed_dir), "--base", "main", "--require-local"]) == 1
    capsys.readouterr()


def test_real_git_stale_receipts_fail_audit_require_local(tmp_path, capsys, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    project = new_project(root)
    justify(root)
    monkeypatch.setattr(
        "slop_guard.adoption.assessment.challenged",
        lambda _p, reps: CHALLENGED if reps.get("python", {}).get("ok") is True else {},
    )
    checks = [
        "adoption." + str(r["id"])
        for r in assess(project, {})
        if r["selected"] and r["id"] != "inventory" and r["id"] not in EXTERNAL
    ]
    cases = "".join(f'<testcase name="{name}"/>' for name in checks)
    junit = '<testsuite tests="1"><testcase name="rate"/></testsuite>'
    checks_xml = f'<testsuite tests="{len(checks)}">{cases}</testsuite>'
    script = (
        "import os\nfrom pathlib import Path\n"
        'd = Path(os.environ["SLOP_GUARD_EVIDENCE"])\n'
        f"(d / 'junit.xml').write_text({junit!r})\n"
        f"(d / 'checks.xml').write_text({checks_xml!r})\n"
        "(d / 'coverage.info').write_text('SF:src/rates.py\\nDA:1,1\\nend_of_record\\n')\n"
    )
    (root / "runner.py").write_text(script)
    (root / POLICY).write_text(
        '[python]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        f'[python-verification]\nrunner = [{json.dumps(sys.executable)}, "runner.py"]\n'
        '[[python-verification.areas]]\nid = "core"\npaths = ["src"]\n'
        f"checks = {json.dumps(checks)}\n"
    )
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    flags = ["--base", "main", "--receipts", str(receipts)]
    _call_json(capsys, ["verify", str(root), "--full", *flags], 0)
    local_ok = _call_json(capsys, ["audit", str(root), *flags, "--require-local"], 0)
    assert _flags(local_ok["adoption"]) == (True, True, False)
    _call_json(capsys, ["audit", str(root), *flags, "--require-complete"], 1)
    (root / "src/rates.py").write_text("PRICE = 99\n")
    stale = _call_json(capsys, ["audit", str(root), *flags, "--require-local"], 1)
    assert "Stale" in str(stale["reports"])
    assert _flags(stale["adoption"]) == (False, False, False)
