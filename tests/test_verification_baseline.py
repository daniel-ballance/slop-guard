"""Verification areas, single-branch adoption, baseline areas, and unmapped file checks."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from slop_guard.cli import main
from slop_guard.config import load_config
from slop_guard.doctor import run_doctor, uncovered_roots
from slop_guard.init import adoption_notes, apply_init

RUNNER = """
import os
import sys
from pathlib import Path

Path("ran.marker").write_text("x")
out = Path(os.environ["SLOP_GUARD_EVIDENCE"])
cases = "".join(f'<testcase name="{name}"/>' for name in sys.argv[1:])
out.joinpath("junit.xml").write_text(f"<testsuite>{cases}</testsuite>")
out.joinpath("checks.xml").write_text('<testsuite><testcase name="live"/></testsuite>')
sources = [name for name in ("src/http/h.py", "src/acp/a.py") if Path(name).is_file()]
out.joinpath("coverage.info").write_text(
    "".join(f"SF:{name}\\nDA:1,1\\nBRDA:1,0,0,1\\nend_of_record\\n" for name in sources)
)
"""


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", ".")
    _git(root, "commit", "-m", message)


def _run(capsys, root: Path, command: str, code: int, *args: str) -> dict:
    capsys.readouterr()
    assert main([command, str(root), "--base", "main", "--json", *args]) == code
    return json.loads(capsys.readouterr().out)


def _policy(transport: str, *, baseline: bool = True) -> str:
    area = '[[python.verification.areas]]\nid = "baseline"\npaths = ["src"]\ntests = ["filter"]\n'
    return f"""
[python]
source_roots = ["src"]
[python.verification]
runner = [{json.dumps(sys.executable)}, "exercise.py", "filter", "new_acp"]
{area if baseline else ""}
[[python.verification.areas]]
id = "transport"
{transport}
"""


def _project(tmp_path: Path, policy: str) -> Path:
    root = tmp_path / "project"
    (root / "src/http").mkdir(parents=True)
    (root / "slop-guard.toml").write_text(policy)
    (root / "exercise.py").write_text(RUNNER)
    (root / ".gitignore").write_text("ran.marker\n")
    (root / "src/http/h.py").write_text("X = 1\n")
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.org")
    _commit(root, "base")
    _git(root, "checkout", "-b", "feature")
    return root


def test_new_directory_and_new_area_work_in_one_branch_with_zero_approval(tmp_path: Path, capsys):
    root = _project(
        tmp_path,
        _policy('paths = ["src/http"]\ntests = ["filter"]\nchecks = ["live"]', baseline=False),
    )
    (root / "src/acp").mkdir()
    (root / "src/acp/a.py").write_text("Y = 1\n")

    unmapped = _run(capsys, root, "verify", 1)
    assert unmapped["plan"]["unmapped"] == ["src/acp/a.py"]
    assert "Unmapped production file(s): src/acp/a.py" in unmapped["missing"][0]
    assert "Skipped the runner" in unmapped["missing"][-1]
    assert not (root / "ran.marker").exists()

    collected = _run(capsys, root, "verify", 1, "--collect-incomplete")
    assert (root / "ran.marker").exists()
    assert collected["observed"]["junit"]["cases"] == ["filter", "new_acp"]

    extra_area = (
        '\n[[python.verification.areas]]\nid = "acp"\npaths = ["src/acp"]\n'
        'tests = ["new_acp"]\nchecks = ["live"]\n'
    )
    (root / "slop-guard.toml").write_text(
        _policy('paths = ["src/http"]\ntests = ["filter"]\nchecks = ["live"]', baseline=False)
        + extra_area
    )
    _commit(root, "add acp area")

    passed = _run(capsys, root, "verify", 0)
    assert passed["plan"]["unmapped"] == []
    assert passed["plan"]["areas"] == {"acp": ["src/acp/a.py"]}
    assert passed["plan"]["tests"] == ["new_acp"]
    assert passed["plan"]["checks"] == ["live"]
    assert passed["policy_weakenings"] == []
    assert _run(capsys, root, "evidence", 0)["ok"] is True


def test_unmapped_css_asset_without_runner_needed_omits_skip_notice(tmp_path: Path, capsys):
    root = _project(tmp_path, _policy('paths = ["src/http"]', baseline=False))
    (root / "src/new").mkdir()
    (root / "src/new/theme.css").write_text("body { color: red; }\n")
    for extra in ((), ("--collect-incomplete",)):
        styled = _run(capsys, root, "verify", 1, *extra)
        assert styled["plan"]["unmapped"] == ["src/new/theme.css"]
        assert "Skipped the runner" not in str(styled["missing"])
        assert "receipt" not in styled


def test_doctor_names_source_roots_without_a_covering_area(tmp_path: Path, capsys):
    root = _project(tmp_path, _policy('paths = ["src/http"]', baseline=False))
    assert uncovered_roots(load_config(root)) == ["src"]
    assert "No verification area covers all of source root src." in str(run_doctor(root).warnings)
    capsys.readouterr()
    assert main(["doctor", str(root), "--json"]) == 0
    assert "baseline area" in capsys.readouterr().out
    (root / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\n')
    assert run_doctor(root).warnings == ()


def test_init_always_writes_slop_guard_toml_with_baseline_area(tmp_path: Path):
    for name in ("plain", "with_pyproject"):
        root = tmp_path / name
        (root / "src").mkdir(parents=True)
        (root / "tests").mkdir()
        (root / "src/a.py").write_text("X = 1\n")
        if name == "with_pyproject":
            (root / "pyproject.toml").write_text('[project]\nname = "demo"\n')
        actions = apply_init(root)
        text = (root / "slop-guard.toml").read_text()
        assert text.index("[[python-verification.areas]]") < text.index("source_roots")
        assert "baseline verification area" in str(adoption_notes(root, actions))
        config = load_config(root)
        assert [(a.id, a.paths) for a in config.verification.areas] == [("baseline", ("src",))]
        assert uncovered_roots(config) == []


@pytest.mark.parametrize("command", ["plan", "evidence"])
def test_collect_incomplete_belongs_to_verify_only(tmp_path: Path, command: str, capsys):
    root = _project(tmp_path, _policy('paths = ["src/http"]'))
    capsys.readouterr()
    assert main([command, str(root), "--base", "main", "--collect-incomplete", "--json"]) == 2
