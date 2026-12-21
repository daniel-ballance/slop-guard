"""Check the portable control implementations, failure reasons and the resulting audit."""

import hashlib
import json
import subprocess
import sys
import tomllib

import pytest
from adoption_fixtures import project as base_project
from adoption_fixtures import update

from slop_guard.adoption import automation, local, provision, replay, rule_review, rules, sequence
from slop_guard.adoption.assessment import assess
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.progress import progress
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Changes

MANIFEST = """[[case]]
source = "src/price.py"
test = "tests/test_api.py::test_price"
current = "PRICE = 10"
defect = "PRICE = 11"
failure = "11 == 10"
"""


def _launch(monkeypatch, *spec, negative=False):
    mode = "negative" if negative else "positive"
    monkeypatch.setattr(sys, "argv", ["check-local", json.dumps(spec), mode])
    local.check_local()


def test_python_supply_rejects_tags_and_wrong_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    repo = tmp_path / ".github/workflows"
    repo.mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text("[project]\nname='post'\nversion='0'\n")
    subprocess.run(["uv", "lock", "--offline"], check=True)
    actions = repo / "ci.yaml"
    actions.write_text("- uses: ./action\n- uses: 'org/repo@" + "f" * 40 + "' # pinned\n")
    _launch(monkeypatch, "python", "supply")
    _launch(monkeypatch, "python", "supply", negative=True)
    actions.write_text("    uses: org/repo@main\n")
    with pytest.raises(ValueError, match="org/repo@main"):
        local._supply("python")
    monkeypatch.setattr(local, "_success", lambda *_: None)
    monkeypatch.setattr(local, "_run", lambda *_: subprocess.CompletedProcess([], 1, "", "offline"))
    with pytest.raises(ValueError, match="Expected a stale lock"):
        _launch(monkeypatch, "python", "supply", negative=True)
    monkeypatch.setattr(
        local, "_run", lambda *_: subprocess.CompletedProcess([], 1, "", "needs to be updated")
    )
    monkeypatch.setattr(local, "_unpinned", lambda *_: [])
    with pytest.raises(ValueError, match="mutable action"):
        _launch(monkeypatch, "python", "supply", negative=True)


def test_frozen_node_manifest_in_disposable_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "package.json").write_text('{"name":"test"}')
    (tmp_path / "pnpm-lock.yaml").write_text("protected")
    assert "local.supply" in automation.commands(inspect_project(tmp_path), "ts")

    def pnpm(work, args):
        assert work != tmp_path
        assert "--offline" in args
        assert "--ignore-scripts" in args
        stale = "guard-probe" in (work / "package.json").read_text()
        (work / "pnpm-lock.yaml").write_text("temporary")
        return subprocess.CompletedProcess(args, int(stale), "ERR_PNPM_OUTDATED_LOCKFILE", "")

    monkeypatch.setattr(local, "_run", pnpm)
    _launch(monkeypatch, "ts", "supply")
    _launch(monkeypatch, "ts", "supply", negative=True)
    assert (tmp_path / "pnpm-lock.yaml").read_text() == "protected"
    (tmp_path / "pnpm-workspace.yaml").touch()
    assert not automation.commands(inspect_project(tmp_path), "ts")
    monkeypatch.setattr(local, "_run", lambda *_: subprocess.CompletedProcess([], 1, "", "failed"))
    with pytest.raises(ValueError, match="failed"):
        local._supply("ts")


def test_architecture_requires_nonempty_graph_and_rejects_direct_imports(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    package = tmp_path / "src/store"
    package.mkdir(parents=True)
    with pytest.raises(ValueError, match="Missing CLI"):
        local._boundary("store.cli", negative=False)
    (package / "cli.py").touch()
    with pytest.raises(ValueError, match="No library"):
        local._boundary("store.cli", negative=False)
    module = package / "__init__.py"
    module.write_text("from .rates import quote\n")
    _launch(monkeypatch, "python", "boundaries", "store.cli")
    _launch(monkeypatch, "python", "boundaries", "store.cli", negative=True)
    assert local.run_local() == 0
    assert module.read_text() == "from .rates import quote\n"
    module.write_text("import store.cli")
    with pytest.raises(local.BoundaryError):
        local._boundary("store.cli", negative=True)
    for edge in ("from . import cli", "from .cli import main", "import store.cli as client"):
        module.write_text(edge)
        with pytest.raises(ValueError, match="imports the CLI"):
            local._boundary("store.cli", negative=False)
    assert local._edges("from .. import cli", "store.sub", "store.cli") == ["store.cli"]
    with pytest.raises(ValueError, match="escapes"):
        local._targets("from .. import cli", "store")
    monkeypatch.setattr(local, "_edges", lambda *_: [])
    with pytest.raises(ValueError, match="Failed to reject"):
        local._boundary("store.cli", negative=True)
    with pytest.raises(ValueError, match="Unknown local"):
        _launch(monkeypatch, "python", "unsupported")


def test_boundary_allows_package_main_entry_and_requires_library_sources(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    package = tmp_path / "src/store"
    package.mkdir(parents=True)
    (package / "cli.py").write_text("def main():\n    return 0\n")
    entry_main = package / "__main__.py"
    entry_main.write_text("from store.cli import main\nmain()\n")
    with pytest.raises(ValueError, match="No library"):
        local._boundary("store.cli", negative=False)
    init = package / "__init__.py"
    init.write_text("from .core import value\n")
    (package / "core.py").write_text("value = 1\n")
    for body in ("from store.cli import main\nmain()\n", "from .cli import main\nmain()\n"):
        entry_main.write_text(body)
        local._boundary("store.cli", negative=False)
        local._boundary("store.cli", negative=True)
        _launch(monkeypatch, "python", "boundaries", "store.cli")
        _launch(monkeypatch, "python", "boundaries", "store.cli", negative=True)
        assert init.read_text() == "from .core import value\n"


def test_boundary_rejects_library_imports_of_package_main(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    package = tmp_path / "src/store"
    sub = package / "sub"
    sub.mkdir(parents=True)
    (package / "cli.py").write_text("def main():\n    return 0\n")
    (package / "__main__.py").write_text("from .cli import main\nmain()\n")
    init = package / "__init__.py"
    core = package / "core.py"
    sub_mod = sub / "mod.py"
    for path in (init, core, sub_mod):
        path.write_text("")
    top_edges = (
        "import store.__main__",
        "from store import __main__",
        "from store.__main__ import main",
        "from . import __main__",
        "from .__main__ import main",
    )
    for target in (init, core):
        for edge in top_edges:
            target.write_text(edge)
            with pytest.raises(local.BoundaryError, match=r"imports the CLI.*store\.__main__"):
                local._boundary("store.cli", negative=False)
        target.write_text("")
    sub_edges = (
        "import store.__main__",
        "from store import __main__",
        "from store.__main__ import main",
        "from .. import __main__",
    )
    for edge in sub_edges:
        sub_mod.write_text(edge)
        with pytest.raises(local.BoundaryError, match=r"imports the CLI.*store\.__main__"):
            local._boundary("store.cli", negative=False)
    sub_mod.write_text("")
    init.write_text("import store.__main__\n")
    with pytest.raises(local.BoundaryError, match=r"imports the CLI.*store\.__main__"):
        local._boundary("store.cli", negative=True)


def test_boundary_checks_nested_main_and_negative_main_probe(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    package = tmp_path / "src/store"
    sub = package / "sub"
    sub.mkdir(parents=True)
    (package / "cli.py").write_text("def main():\n    return 0\n")
    (package / "__main__.py").write_text("from .cli import main\nmain()\n")
    (package / "__init__.py").write_text("")
    nested_main = sub / "__main__.py"
    nested_cases = (
        ("from store.cli import main", r"store\.cli"),
        ("from .. import cli", r"store\.cli"),
        ("import store.__main__", r"store\.__main__"),
        ("from .. import __main__", r"store\.__main__"),
    )
    for edge, expected in nested_cases:
        nested_main.write_text(edge)
        with pytest.raises(local.BoundaryError, match=rf"imports the CLI.*{expected}"):
            local._boundary("store.cli", negative=False)
    nested_main.unlink()
    real_edges = local._edges

    def only_cli(source, pkg, entry):
        if entry == "store.__main__":
            return []
        return real_edges(source, pkg, entry)

    monkeypatch.setattr(local, "_edges", only_cli)
    with pytest.raises(ValueError, match=r"Failed to reject.*store\.__main__"):
        local._boundary("store.cli", negative=True)


def test_composition_reuses_only_the_verified_package_boundary(tmp_path):
    base_project(tmp_path)
    package = tmp_path / "src/parcel"
    package.mkdir()
    (tmp_path / "src/rates.py").rename(package / "rates.py")
    (package / "__init__.py").touch()
    (package / "cli.py").touch()
    (tmp_path / "uv.lock").touch()
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\nship="parcel.cli:main"')
    candidate = update(tmp_path)
    names = ["local.boundaries", "local.boundaries.negative"]
    record: dict[str, object] = {
        "ok": True,
        "plan": {"checks": names, "tests": []},
        "observed": {"checks": {"cases": names.copy()}},
    }
    reports = {"python": record}

    def state():
        current = inspect_project(tmp_path)
        return progress(current, assess(current, reports), reports)

    initial = state()
    assert "composition" in initial["actionable"]
    initial["actionable"] = ["composition"]
    task = sequence._task(candidate, assess(candidate, reports), initial)
    assert task is not None
    assert 'reuse = "local.boundaries"' in str(task["recipe"])
    assert not task["checks"]
    path = tmp_path / rules.MANIFEST
    row = (
        '[python.rationale]\ncomposition={source="pyproject.toml", evidence="parcel.cli", '
        'reason="Library code must stay independent of CLI parsing", reuse="local.boundaries"}'
    )
    path.write_text(row)
    preview = progress(candidate, assess(candidate, {}), {})
    assert "composition" not in preview["rationale_needed"]
    assert "composition" in preview["actionable"]
    changes = Changes()
    provision.provision(candidate, changes)
    assert not changes.contents
    assert "composition" in state()["challenged"]
    assert "composition" not in state()["pending"]
    path.write_text(row.replace("parcel.cli", "absent"))
    assert "composition" in state()["rationale_needed"]
    path.write_text(row)
    (tmp_path / "src/extra.py").touch()
    assert "composition" in state()["actionable"]
    (tmp_path / "src/extra.py").unlink()
    names.pop()
    assert "composition" in state()["rationale_needed"]
    imports = (
        '\n[[python.imports]]\ncapability="composition"\nsource="src/parcel/rates.py"'
        '\nforbid=["parcel.cli"]'
    )
    path.write_text(row + imports)
    with pytest.raises(ValueError, match="separate composition"):
        rules.settings_for(candidate, "python")
    path.write_text(imports)
    assert rule_review.warnings(candidate, "python", rules.settings_for(candidate, "python"))
    (package / "__main__.py").touch()
    with_main = inspect_project(tmp_path)
    path.write_text(imports.replace("src/parcel/rates.py", "src/parcel/__main__.py"))
    assert not rule_review.warnings(with_main, "python", rules.settings_for(with_main, "python"))


def _project(root):
    (root / "verification").mkdir()
    (root / "tests").mkdir()
    (root / "src").mkdir()
    (root / "src/price.py").write_text("PRICE = 10\n")
    (root / "tests/test_api.py").write_text(
        "from price import PRICE\n\ndef test_price():\n    assert PRICE == 10\n"
    )
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath=["src"]\n')
    path = root / automation.REGRESSIONS
    path.write_text(MANIFEST)
    return path


def test_named_pytest_defect_must_fail_for_the_right_reason(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manifest = _project(tmp_path)

    def run_case(work, args):
        assert work != tmp_path
        return subprocess.run(
            [sys.executable, "-I", *args[5:]], cwd=work, check=False, text=True, capture_output=True
        )

    monkeypatch.setattr(local, "_run", run_case)
    _launch(monkeypatch, "python", "feedback")
    _launch(monkeypatch, "python", "feedback", negative=True)
    assert (tmp_path / "src/price.py").read_text() == "PRICE = 10\n"
    monkeypatch.setattr(sys, "argv", ["check-local", '["python", "feedback"]', "negative"])
    manifest.write_text(MANIFEST.replace("10", "99"))
    assert local.run_local() == local.FailureKind.STALE_PROBE
    manifest.write_text(MANIFEST.replace("11 == 10", "other reason"))
    with pytest.raises(ValueError, match="Wrong regression"):
        _launch(monkeypatch, "python", "feedback", negative=True)


def test_reject_invalid_or_ambiguous_regression(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manifest = _project(tmp_path)
    for data, message in (
        ("", "at least one"),
        ("[[case]]", "Each case"),
        (MANIFEST.replace("src/price", "src/../price"), "under src"),
        (MANIFEST.replace("11", "10"), "nontrivial"),
        (MANIFEST.replace("::test_price", ""), "unparameterized"),
    ):
        manifest.write_text(data)
        with pytest.raises(ValueError, match=message):
            _launch(monkeypatch, "python", "feedback", negative=True)
    (tmp_path / "src/fake").symlink_to(tmp_path / "tests")
    with pytest.raises(ValueError, match="symlink"):
        local._fixture(tmp_path / "copy")


def test_reject_missing_malformed_or_unrelated_results(tmp_path, monkeypatch):
    case = tomllib.loads(MANIFEST)["case"][0]
    monkeypatch.setattr(local, "_run", lambda *_: subprocess.CompletedProcess([], 1, "crash", ""))
    report = tmp_path / "case.xml"
    with pytest.raises(ValueError, match="crash"):
        local._pytest(tmp_path, case, negative=True)
    for text, message in (
        ("<!DOCTYPE bad>", "document type"),
        ("<testsuite/>", "exactly one"),
        ('<testcase name="test_price"><error/></testcase>', "Wrong regression"),
        (
            '<testcase name="test_price"><failure message="TypeError: 11 == 10"/></testcase>',
            "Wrong regression",
        ),
    ):
        report.write_text(f"<testsuite>{text}</testsuite>")
        with pytest.raises(ValueError, match=message):
            local._pytest(tmp_path, case, negative=True)


def test_probes_cannot_accept_arbitrary_engine_failure(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").touch()
    project = inspect_project(tmp_path)
    path = tmp_path / "report"
    record: dict[str, object] = {"ok": True, "receipt": str(path)}
    reports = {"python": record}
    original = {"plan": {"full": True}, "reports": {"junit.xml": "raw"}}
    replay.probe_receipts(project, "HEAD", {"python": {"ok": False}})
    path.write_text(json.dumps({"reports": {}}))
    replay.probe_receipts(project, "HEAD", reports)
    assert "receipt_probes" not in record
    path.write_text(json.dumps(original))
    monkeypatch.setattr(replay, "invoke", lambda *_: (1, {"missing": ["unrelated"]}))
    with pytest.raises(ValueError, match="Stale evidence"):
        replay.probe_receipts(project, "HEAD", reports)
    assert json.loads(path.read_text()) == original


def test_automatic_credit_requires_both_registered_commands(tmp_path):
    project_root = tmp_path / "root"
    project_root.mkdir()
    _project(project_root)
    (project_root / "uv.lock").touch()
    scripts = '[project.scripts]\nship="store.cli:main"\nother="unknown.main:run"\n'
    (project_root / "pyproject.toml").write_text(scripts)
    package = project_root / "src/store"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "cli.py").touch()
    (project_root / POLICY).write_text(
        f"[python-verification]\nrunner={json.dumps(TASK_RUNNER)}\n[python]\nsource_roots=['src']"
    )
    (project_root / TASKS).write_text("[python]\n[python.checks]\n")
    (project_root / ADAPTER).write_text(provision.launcher("runner"))
    changes = Changes()
    provision.provision(inspect_project(project_root), changes)
    for name, content in changes.contents.items():
        (project_root / name).write_text(content)
    project = inspect_project(project_root)
    names = list(automation.commands(project, "python"))
    report: dict[str, object] = {
        "ok": True,
        "plan": {"checks": names},
        "observed": {"checks": {"cases": names.copy()}},
    }
    checked = automation.controls(project, {"python": report})
    assert set(checked) == {"boundaries", "feedback", "supply"}
    previous = "previous portable runner"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(automation, "PREVIOUS_LOCAL", hashlib.sha256(previous.encode()).hexdigest())
        (project_root / automation.LOCAL).write_text(previous)
        upgrades = Changes()
        provision.provision(project, upgrades)
        assert upgrades.contents == {automation.LOCAL: automation.template()}
        (project_root / automation.LOCAL).write_text(automation.template())
    names.remove("local.supply.negative")
    assert "supply" not in automation.controls(project, {"python": report})
    assert not automation.controls(project, {"python": {"ok": False}})
    (project_root / automation.LOCAL).write_text("print('custom')")
    assert not automation.controls(project, {"python": report})
    changes = Changes()
    provision.provision(inspect_project(project_root), changes)
    assert "Preserved custom" in str(changes.warnings)
    assert not changes.contents


def test_regression_preparation_runs_project_script_before_injection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    base_project(tmp_path)
    subprocess.run(["uv", "lock", "--offline"], check=True)
    (tmp_path / automation.REGRESSIONS).write_text(
        MANIFEST.replace("price.py", "rates.py").replace("PRICE = 10", "PRICE = 42")
    )
    command = json.dumps([sys.executable, "-I", "verification/prep"])
    (tmp_path / TASKS).write_text(f"[python]\nprepare={command}\n")
    (tmp_path / "verification/prep").write_text(
        "from pathlib import Path\n"
        "assert 'PRICE = 42' in Path('src/rates.py').read_text()\n"
        "Path('ready').touch(exist_ok=False)\n"
        "raise SystemExit('fixture install failed')\n"
    )
    with pytest.raises(local.CheckError, match="fixture install failed") as error:
        _launch(monkeypatch, "python", "feedback", negative=True)
    assert error.value.kind == local.FailureKind.PREPARATION_FAILED
    assert not (tmp_path / "ready").exists()
