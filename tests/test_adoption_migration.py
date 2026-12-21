"""Tests for safe legacy pyproject.toml migration (`guard migrate`)."""

import json
import tomllib

import pytest

from slop_guard.adoption import migrate, provision
from slop_guard.adoption.cli import main
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Options, propose

CUSTOM_PYTEST_RUNNER = [
    "uv",
    "run",
    "--locked",
    "pytest",
    "-q",
    "--cov=src/demo",
    "--cov-fail-under=85",
    "--cov-report=lcov:{evidence}/coverage.info",
    "--junitxml={evidence}/junit.xml",
]


def _make_legacy_repo(tmp_path, *, extra_policy="", verif_block="", ts_sg=""):
    (tmp_path / "src/demo").mkdir(parents=True)
    (tmp_path / "src/demo/__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_demo.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    pyproject = (
        '[project]\nname = "demo"\nversion = "0.1.0"\n'
        '[dependency-groups]\ndev = ["pytest", "pytest-cov"]\n\n'
        "# unrelated comment\n"
        "[tool.ruff]\nline-length = 100\n\n"
        '[tool.slop-guard]\nsource_roots = ["src"]\ntest_roots = ["tests"]\n'
        f"{extra_policy}\n"
        f"{verif_block}"
    )
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    if ts_sg:
        (tmp_path / POLICY).write_text(ts_sg, encoding="utf-8")
    return tmp_path


def _call_migrate(capsys, root, *args, expected=0):
    code = main(["migrate", str(root), "--json", *args])
    data = json.loads(capsys.readouterr().out)
    assert code == expected, data
    return data


def test_migrate_preview_apply_idempotent_and_large_policy(tmp_path, capsys):
    verif = (
        "[tool.slop-guard-verification]\n"
        f"runner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
        "min_tests = 12\nmutation_score = 0.85\n\n"
        '[tool.slop-guard-verification.profiles.nightly]\nrunner = ["pytest", "-m", "nightly"]\n\n'
        '[[tool.slop-guard-verification.areas]]\nid = "core"\npaths = ["src"]\n'
        'tests = ["test_ok"]\nchecks = ["lint"]\ngates = ["mutation"]\n'
        'scenarios = ["happy"]\nregressions = { test_ok = "boom" }\n'
        'profile_checks = { nightly = ["deep"] }\n'
    )
    extra = (
        'allowed_tool_configs = ["pyproject.toml", "tach.toml"]\n'
        'disabled_rules = ["shim-budget-exceeded", "max-file-loc", "unknown-custom"]\n'
        'required_version = ">=0.3.0"\n'
    )
    root = _make_legacy_repo(tmp_path, extra_policy=extra, verif_block=verif)
    before_py = (root / "pyproject.toml").read_text(encoding="utf-8")

    preview = _call_migrate(capsys, root, "--plan")
    assert preview["preview"] is True
    assert [a["path"] for a in preview["actions"]] == [POLICY, "pyproject.toml"]
    assert not (root / POLICY).exists()
    assert (root / "pyproject.toml").read_text(encoding="utf-8") == before_py
    assert any("shim-budget-exceeded" in w for w in preview["warnings"])

    applied = _call_migrate(capsys, root)
    assert [a["path"] for a in applied["actions"]] == [POLICY, "pyproject.toml"]
    for item in preview["actions"]:
        assert (root / item["path"]).read_text(encoding="utf-8") == item["content"]

    sg = tomllib.loads((root / POLICY).read_text(encoding="utf-8"))
    assert sg["python"]["allowed_tool_configs"] == [
        "pyproject.toml",
        "tach.toml",
        "slop-guard.toml",
    ]
    assert sg["python"]["disabled_rules"] == ["max-file-loc", "unknown-custom"]
    assert sg["python"]["required_version"] == ">=0.3.0"
    assert sg["python-verification"]["min_tests"] == 12
    assert sg["python-verification"]["areas"][0]["regressions"] == {"test_ok": "boom"}
    assert sg["python-verification"]["profiles"]["nightly"]["runner"] == ["pytest", "-m", "nightly"]
    assert (
        "slop-guard"
        not in tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
    )

    again = _call_migrate(capsys, root)
    assert again["actions"] == []


def test_migrate_omitted_allowlist_retired_only_and_mixed_ts_no_newline(tmp_path, capsys):
    ts_sg = '[ts]\nsource_roots = ["web"]'
    extra = 'disabled_rules = ["shim-budget-exceeded"]\n'
    root = _make_legacy_repo(tmp_path, extra_policy=extra, ts_sg=ts_sg)
    _call_migrate(capsys, root)
    sg_text = (root / POLICY).read_text(encoding="utf-8")
    assert sg_text.startswith(ts_sg + "\n\n[python]\n")
    sg = tomllib.loads(sg_text)
    assert "allowed_tool_configs" not in sg["python"]
    assert "disabled_rules" not in sg["python"]
    assert sg["ts"] == {"source_roots": ["web"]}


def test_migrate_tasks_during_and_after_relocation(tmp_path, capsys):
    verif = (
        "[tool.slop-guard-verification]\n"
        f"runner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
        "min_tests = 5\n\n"
        '[tool.slop-guard-verification.profiles.nightly]\nrunner = ["pytest", "-m", "nightly"]\n\n'
        '[[tool.slop-guard-verification.areas]]\nid = "core"\npaths = ["src"]\n'
        'profile_checks = { nightly = ["slow"] }\n'
    )
    root = _make_legacy_repo(tmp_path, verif_block=verif)
    res = _call_migrate(capsys, root, "--tasks")
    assert [a["path"] for a in res["actions"]] == [ADAPTER, TASKS, POLICY, "pyproject.toml"]
    tasks_cfg = tomllib.loads((root / TASKS).read_text(encoding="utf-8"))
    assert tasks_cfg["python"]["suite"] == CUSTOM_PYTEST_RUNNER
    assert tasks_cfg["python"]["always_run_suite"] is True
    sg_cfg = tomllib.loads((root / POLICY).read_text(encoding="utf-8"))
    assert sg_cfg["python-verification"]["runner"] == TASK_RUNNER
    assert _call_migrate(capsys, root, "--tasks")["actions"] == []
    (root / ADAPTER).unlink()
    repaired = _call_migrate(capsys, root, "--tasks")
    assert [a["path"] for a in repaired["actions"]] == [ADAPTER]


def test_migrate_tasks_after_relocation_and_no_prior_runner(tmp_path, capsys):
    root = _make_legacy_repo(
        tmp_path,
        verif_block="[tool.slop-guard.verification]\nmin_tests = 3\n",
    )
    _call_migrate(capsys, root)
    res = _call_migrate(capsys, root, "--tasks")
    assert [a["path"] for a in res["actions"]] == [ADAPTER, TASKS, POLICY]
    tasks_cfg = tomllib.loads((root / TASKS).read_text(encoding="utf-8"))
    assert "always_run_suite" not in tasks_cfg["python"]
    assert tasks_cfg["python"]["suite"][:4] == ["uv", "run", "--locked", "pytest"]

    (root / TASKS).unlink()
    rebuilt = _call_migrate(capsys, root, "--tasks")
    assert [a["path"] for a in rebuilt["actions"]] == [TASKS]


def test_migrate_tasks_rejects_opaque_runner_missing_bindings_and_custom_adapter(tmp_path, capsys):
    root = _make_legacy_repo(
        tmp_path,
        verif_block='[tool.slop-guard-verification]\nrunner = ["touch", "pwned"]\n',
    )
    err = _call_migrate(capsys, root, "--tasks", expected=2)
    assert "opaque" in err["error"]
    assert not (root / "pwned").exists()
    assert not (root / POLICY).exists()

    need_check = _make_legacy_repo(
        tmp_path / "need_check",
        verif_block=(
            f"[tool.slop-guard-verification]\nrunner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
            '[[tool.slop-guard-verification.areas]]\nid = "a"\npaths = ["src"]\n'
            'checks = ["lint.ruff"]\nprofile_checks = { ci = ["extra"] }\n'
        ),
    )
    err = _call_migrate(capsys, need_check, "--tasks", expected=2)
    assert "lint.ruff" in err["error"]
    assert "extra" in err["error"]

    need_reports = _make_legacy_repo(
        tmp_path / "need_reports",
        verif_block=(
            f"[tool.slop-guard-verification]\nrunner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
            '[[tool.slop-guard-verification.areas]]\nid = "a"\npaths = ["src"]\n'
            'gates = ["mutation", "conformance"]\nregressions = { test_ok = "fail" }\n'
        ),
    )
    err = _call_migrate(capsys, need_reports, "--tasks", expected=2)
    for rep in ("conformance.json", "mutation.txt", "regressions.json"):
        assert rep in err["error"]

    runner_block = f"[tool.slop-guard-verification]\nrunner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
    custom_adapter = _make_legacy_repo(
        tmp_path / "custom_adapter",
        verif_block=runner_block,
    )
    (custom_adapter / "verification").mkdir()
    (custom_adapter / ADAPTER).write_text("# custom\n", encoding="utf-8")
    assert "custom" in _call_migrate(capsys, custom_adapter, "--tasks", expected=2)["error"]

    conflict_tasks = _make_legacy_repo(
        tmp_path / "conflict_tasks",
        verif_block=runner_block,
    )
    (conflict_tasks / "verification").mkdir()
    (conflict_tasks / TASKS).write_text('[python]\nsuite = ["pytest"]\n', encoding="utf-8")
    assert "Conflicting" in _call_migrate(capsys, conflict_tasks, "--tasks", expected=2)["error"]

    incompat_tasks = _make_legacy_repo(tmp_path / "incompat_tasks")
    (incompat_tasks / "verification").mkdir()
    (incompat_tasks / TASKS).write_text('[python]\nsuite = ["pytest"]\n', encoding="utf-8")
    assert "Incompatible" in _call_migrate(capsys, incompat_tasks, "--tasks", expected=2)["error"]

    compat_tasks = _make_legacy_repo(tmp_path / "compat_tasks")
    (compat_tasks / "verification").mkdir()
    (compat_tasks / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n", encoding="utf-8"
    )
    _call_migrate(capsys, compat_tasks, "--tasks")


def test_migrate_rejects_conflicts_orphans_duplicates_and_bad_cli_flags(tmp_path, capsys):
    competing = _make_legacy_repo(
        tmp_path / "competing", ts_sg='[python]\nsource_roots = ["src"]\n'
    )
    assert "Competing" in _call_migrate(capsys, competing, expected=2)["error"]

    orphan_py = tmp_path / "orphan_py"
    orphan_py.mkdir()
    (orphan_py / "pyproject.toml").write_text("[tool.slop-guard-verification]\nmin_tests = 1\n")
    assert "Orphan" in _call_migrate(capsys, orphan_py, expected=2)["error"]

    orphan_sg = tmp_path / "orphan_sg"
    orphan_sg.mkdir()
    (orphan_sg / POLICY).write_text("[python-verification]\nmin_tests = 1\n")
    assert "Orphan" in _call_migrate(capsys, orphan_sg, expected=2)["error"]

    dup = tmp_path / "dup"
    dup.mkdir()
    (dup / "pyproject.toml").write_text(
        '[tool.slop-guard]\nsource_roots = ["src"]\n'
        "[tool.slop-guard.verification]\nmin_tests = 1\n"
        "[tool.slop-guard-verification]\nmin_tests = 2\n"
    )
    assert "Duplicate" in _call_migrate(capsys, dup, expected=2)["error"]

    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "pyproject.toml").write_text('[project]\nname = "empty"\n')
    assert _call_migrate(capsys, empty)["actions"] == []
    assert _call_migrate(capsys, empty, "--tasks", expected=2)["ok"] is False

    no_lock = _make_legacy_repo(tmp_path / "no_lock")
    (no_lock / "uv.lock").unlink()
    assert "lockfile" in _call_migrate(capsys, no_lock, "--tasks", expected=2)["error"]

    for bad_flag in ("--github", "--base", "--owner", "--package", "--receipts"):
        assert main(["migrate", str(empty), bad_flag]) == 2
        capsys.readouterr()


def test_migrate_rollback_on_write_failure_and_legacy_hint_in_adopt(tmp_path, monkeypatch):
    root = _make_legacy_repo(tmp_path)
    original_py = (root / "pyproject.toml").read_text(encoding="utf-8")
    changes = migrate.plan_migration(inspect_project(root))

    calls = []
    real_write = migrate._write_atomic

    def flaky_write(path, data, mode):
        calls.append(path.name)
        if path.name == "pyproject.toml":
            msg = "disk full"
            raise OSError(msg)
        real_write(path, data, mode)

    monkeypatch.setattr(migrate, "_write_atomic", flaky_write)
    with pytest.raises(OSError, match="disk full"):
        migrate.apply_migration(root, changes, preview=False)
    assert calls == [POLICY, "pyproject.toml"]
    assert not (root / POLICY).exists()
    assert (root / "pyproject.toml").read_text(encoding="utf-8") == original_py

    adopt_changes = propose(inspect_project(root), Options(tasks=True))
    assert any("guard migrate --plan" in w for w in adopt_changes.warnings)

    ts_root = _make_legacy_repo(tmp_path / "ts_rollback", ts_sg='[ts]\nsource_roots = ["web"]\n')
    orig_ts = (ts_root / POLICY).read_text(encoding="utf-8")
    ts_changes = migrate.plan_migration(inspect_project(ts_root))
    with pytest.raises(OSError, match="disk full"):
        migrate.apply_migration(ts_root, ts_changes, preview=False)
    assert (ts_root / POLICY).read_text(encoding="utf-8") == orig_ts


def test_migrate_edge_validations_and_atomic_replace_cleanup(tmp_path, monkeypatch):
    with pytest.raises(TypeError, match="requires a table"):
        migrate._unpack_pair("pyproject.toml", {"slop-guard": "bad"}, "slop-guard")
    with pytest.raises(ValueError, match="Duplicate verification"):
        migrate._unpack_pair(
            "pyproject.toml",
            {"slop-guard": {"verification": {}}, "slop-guard-verification": {}},
            "slop-guard",
        )
    with pytest.raises(TypeError, match="requires a table"):
        migrate._unpack_pair(
            "pyproject.toml",
            {"slop-guard": {}, "slop-guard-verification": "bad"},
            "slop-guard",
        )
    with pytest.raises(TypeError, match="requires a table for verification"):
        migrate._unpack_pair("pyproject.toml", {"slop-guard": {"verification": 1}}, "slop-guard")
    with pytest.raises(TypeError, match="allowed_tool_configs"):
        migrate._transform_policy({"allowed_tool_configs": "bad"}, [])
    assert migrate._transform_policy({"disabled_rules": "bad"}, []) == {"disabled_rules": "bad"}

    root = _make_legacy_repo(tmp_path / "task_nolock")
    (root / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    (root / "uv.lock").unlink()
    (root / POLICY).write_text(
        '[python]\nsource_roots = ["src"]\n'
        f"[python-verification]\nrunner = {json.dumps(TASK_RUNNER)}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Cannot generate"):
        migrate.plan_migration(inspect_project(root), tasks=True)

    with pytest.raises(ValueError, match="semantic round-trip"):
        migrate._verify_config_pair(
            '[tool.slop-guard]\nsource_roots = ["src"]\n',
            "",
            "",
            '[python]\nsource_roots = ["src"]\ndisabled_rules = ["max-file-loc"]\n',
            tasks=False,
        )
    with pytest.raises(ValueError, match="changed field"):
        migrate._verify_config_pair(
            '[tool.slop-guard]\nsource_roots = ["src"]\nmax_file_loc = 300\n',
            "",
            "",
            '[python]\nsource_roots = ["src"]\nmax_file_loc = 350\n',
            tasks=False,
        )

    bad_dir = tmp_path / "dir_target"
    (bad_dir / POLICY).mkdir(parents=True)
    with pytest.raises(ValueError, match="regular file"):
        migrate.apply_migration(bad_dir, migrate.Changes(contents={POLICY: ""}), preview=True)

    atomic_dir = tmp_path / "atomic"
    atomic_dir.mkdir()

    def fail_replace(self, target):
        msg = "replace boom"
        raise OSError(msg)

    monkeypatch.setattr(migrate.Path, "replace", fail_replace)
    with pytest.raises(OSError, match="replace boom"):
        migrate._write_atomic(atomic_dir / "out.toml", b"x", None)
    assert list(atomic_dir.iterdir()) == []


def test_migrate_tasks_validates_task_runner_bindings_and_suite_and_lockfile(tmp_path, capsys):
    sg_missing_tasks = (
        '[python]\nsource_roots = ["src"]\n'
        f"[python-verification]\nrunner = {json.dumps(TASK_RUNNER)}\n"
        '[[python-verification.areas]]\nid = "core"\npaths = ["src"]\n'
        'checks = ["lint"]\ngates = ["mutation"]\n'
    )
    missing_root = tmp_path / "missing_tasks"
    missing_root.mkdir()
    (missing_root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (missing_root / "pyproject.toml").write_text(
        '[dependency-groups]\ndev = ["pytest", "pytest-cov"]\n', encoding="utf-8"
    )
    (missing_root / POLICY).write_text(sg_missing_tasks, encoding="utf-8")
    err = _call_migrate(capsys, missing_root, "--tasks", expected=2)
    assert "lint" in err["error"]

    (missing_root / "verification").mkdir()
    (missing_root / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
        '[python.checks]\nlint = []\n[python.reports]\n"mutation.txt" = []\n',
        encoding="utf-8",
    )
    assert "lint" in _call_migrate(capsys, missing_root, "--tasks", expected=2)["error"]

    (missing_root / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
        '[python.checks]\nlint = ["ruff"]\n[python.reports]\n"mutation.txt" = ["  "]\n',
        encoding="utf-8",
    )
    assert "mutation.txt" in _call_migrate(capsys, missing_root, "--tasks", expected=2)["error"]

    (missing_root / TASKS).write_text(
        '[python]\nsuite = []\n[python.checks]\nlint = ["ruff"]\n'
        '[python.reports]\n"mutation.txt" = ["mutmut"]\n',
        encoding="utf-8",
    )
    assert (
        "Invalid [python] suite"
        in _call_migrate(capsys, missing_root, "--tasks", expected=2)["error"]
    )

    prof_task_runner = _make_legacy_repo(
        tmp_path / "prof_task_runner",
        verif_block=(
            f"[tool.slop-guard-verification]\nrunner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
            f"[tool.slop-guard-verification.profiles.ci]\nrunner = {json.dumps(TASK_RUNNER)}\n"
            '[[tool.slop-guard-verification.areas]]\nid = "core"\npaths = ["src"]\n'
            'profile_checks = { ci = ["deep"] }\n'
        ),
    )
    assert "deep" in _call_migrate(capsys, prof_task_runner, "--tasks", expected=2)["error"]

    nolock_direct = _make_legacy_repo(
        tmp_path / "nolock_direct",
        verif_block=(
            f"[tool.slop-guard-verification]\nrunner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
        ),
    )
    (nolock_direct / "uv.lock").unlink()
    assert "lockfile" in _call_migrate(capsys, nolock_direct, "--tasks", expected=2)["error"]

    nolock_tasks = _make_legacy_repo(tmp_path / "nolock_tasks")
    (nolock_tasks / "uv.lock").unlink()
    (nolock_tasks / "verification").mkdir()
    (nolock_tasks / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n", encoding="utf-8"
    )
    assert "Incompatible" in _call_migrate(capsys, nolock_tasks, "--tasks", expected=2)["error"]


def test_migrate_cleans_retired_rules_in_existing_slop_guard_toml_and_empty_collections(
    tmp_path, capsys
):
    sg_root = tmp_path / "existing_sg"
    (sg_root / "src/demo").mkdir(parents=True)
    (sg_root / "src/demo/__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (sg_root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (sg_root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\n'
        '[dependency-groups]\ndev = ["pytest", "pytest-cov"]\n',
        encoding="utf-8",
    )
    (sg_root / POLICY).write_text(
        '[ts]\nsource_roots = ["web"]\n\n'
        '[python]\nsource_roots = ["src"]\n'
        'disabled_rules = ["shim-budget-exceeded", "max-file-loc"]\n\n'
        "[python-verification]\n"
        f"runner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n",
        encoding="utf-8",
    )
    res_tasks = _call_migrate(capsys, sg_root, "--tasks")
    assert any("shim-budget-exceeded" in w for w in res_tasks["warnings"])
    sg_after = tomllib.loads((sg_root / POLICY).read_text(encoding="utf-8"))
    assert sg_after["ts"] == {"source_roots": ["web"]}
    assert sg_after["python"]["disabled_rules"] == ["max-file-loc"]
    assert sg_after["python-verification"]["runner"] == TASK_RUNNER

    plain_root = tmp_path / "plain_sg"
    plain_root.mkdir()
    (plain_root / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (plain_root / POLICY).write_text(
        '[ts]\nsource_roots = ["web"]\n\n'
        '[python]\nsource_roots = ["src"]\n'
        'disabled_rules = ["shim-budget-exceeded"]\n',
        encoding="utf-8",
    )
    res_plain = _call_migrate(capsys, plain_root)
    assert [a["path"] for a in res_plain["actions"]] == [POLICY]
    assert any("shim-budget-exceeded" in w for w in res_plain["warnings"])
    sg_plain = tomllib.loads((plain_root / POLICY).read_text(encoding="utf-8"))
    assert "disabled_rules" not in sg_plain["python"]
    assert sg_plain["ts"] == {"source_roots": ["web"]}
    assert _call_migrate(capsys, plain_root)["actions"] == []

    (sg_root / POLICY).write_text(
        '[ts]\nsource_roots = ["web"]\n\n'
        '[python]\nsource_roots = ["src"]\n'
        'disabled_rules = ["shim-budget-exceeded"]\n\n'
        f"[python-verification]\nrunner = {json.dumps(TASK_RUNNER)}\n",
        encoding="utf-8",
    )
    res_task_retired = _call_migrate(capsys, sg_root, "--tasks")
    assert [a["path"] for a in res_task_retired["actions"]] == [POLICY]
    assert (
        "disabled_rules"
        not in tomllib.loads((sg_root / POLICY).read_text(encoding="utf-8"))["python"]
    )

    empty_root = _make_legacy_repo(
        tmp_path / "empty_collections",
        verif_block=(
            f"[tool.slop-guard-verification]\nrunner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
            "profiles = {}\nareas = []\n"
        ),
    )
    _call_migrate(capsys, empty_root, "--tasks")
    sg_empty = tomllib.loads((empty_root / POLICY).read_text(encoding="utf-8"))
    assert sg_empty["python-verification"]["profiles"] == {}
    assert sg_empty["python-verification"]["areas"] == []


def test_migrate_tasks_suite_only_guard_tasks_then_resume_provision(tmp_path, capsys):
    root = _make_legacy_repo(
        tmp_path / "suite_only_resume",
        verif_block=(
            f"[tool.slop-guard-verification]\nrunner = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n"
        ),
    )
    (root / "verification").mkdir()
    (root / TASKS).write_text(
        f"[python]\nsuite = {json.dumps(CUSTOM_PYTEST_RUNNER)}\n", encoding="utf-8"
    )
    _call_migrate(capsys, root, "--tasks")
    project = inspect_project(root)
    resume_changes = migrate.Changes()
    provision.provision(project, resume_changes)
    assert TASKS in resume_changes.contents
    parsed_tasks = tomllib.loads(resume_changes.contents[TASKS])
    assert parsed_tasks["python"]["suite"] == CUSTOM_PYTEST_RUNNER
    assert parsed_tasks["python"]["checks"]
