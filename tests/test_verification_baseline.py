"""A baseline area keeps new directories classified so a feature needs one approval."""

import io
import json
import subprocess
import sys
from pathlib import Path

from slop_guard.approval import ApproveStreams, run_approve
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


def _approve(root: Path) -> None:
    out = io.StringIO()
    streams = ApproveStreams(
        is_tty=lambda: True, prompt=lambda _: "approve", stdout=out, stderr=out
    )
    assert run_approve(root, "main", io=streams) == 0
    _commit(root, "approval")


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


def test_new_directory_passes_in_one_change_with_its_area_requirements(tmp_path: Path, capsys):
    root = _project(
        tmp_path, _policy('paths = ["src/http"]\ntests = ["filter"]\nchecks = ["live"]')
    )
    assert uncovered_roots(load_config(root)) == []
    (root / "src/acp").mkdir()
    (root / "src/acp/a.py").write_text("Y = 1\n")
    candidate = 'paths = ["src/http", "src/acp"]\ntests = ["filter", "new_acp"]\nchecks = ["live"]'
    (root / "slop-guard.toml").write_text(_policy(candidate))
    _commit(root, "feature")

    unapproved = _run(capsys, root, "plan", 1)
    assert unapproved["plan"]["unmapped"] == []
    assert unapproved["plan"]["areas"] == {"baseline": ["src/acp/a.py"]}
    assert unapproved["plan"]["checks"] == []

    _approve(root)
    passed = _run(capsys, root, "verify", 0)
    assert passed["plan"]["unmapped"] == []
    assert passed["plan"]["areas"] == {"baseline": ["src/acp/a.py"], "transport": ["src/acp/a.py"]}
    assert passed["plan"]["tests"] == ["filter", "new_acp"]
    assert passed["plan"]["checks"] == ["live"]
    assert passed["approved_additions"] == {
        "transport": {"paths": ["src/acp"], "tests": ["new_acp"]}
    }
    assert _run(capsys, root, "evidence", 0)["ok"] is True


def test_doctor_names_source_roots_without_a_covering_area(tmp_path: Path, capsys):
    root = _project(tmp_path, _policy('paths = ["src/http"]', baseline=False))
    assert uncovered_roots(load_config(root)) == ["src"]
    assert "No verification area covers all of source root src." in str(run_doctor(root).warnings)
    capsys.readouterr()
    assert main(["doctor", str(root), "--json"]) == 0
    assert "Add a baseline area for the root." in capsys.readouterr().out
    (root / "slop-guard.toml").write_text('[python]\nsource_roots = ["src"]\n')
    assert run_doctor(root).warnings == ()


def test_init_writes_a_baseline_area_ahead_of_the_static_policy(tmp_path: Path):
    for name, header in (
        ("slop-guard.toml", "[[python-verification.areas]]"),
        ("pyproject.toml", "[[tool.slop-guard-verification.areas]]"),
    ):
        root = tmp_path / name.split(".")[0]
        (root / "src").mkdir(parents=True)
        (root / "tests").mkdir()
        (root / "src/a.py").write_text("X = 1\n")
        if name == "pyproject.toml":
            (root / name).write_text('[project]\nname = "demo"\n')
        actions = apply_init(root)
        text = (root / name).read_text()
        assert text.index(header) < text.index("source_roots")
        assert "A baseline verification area keeps new directories classified" in str(
            adoption_notes(root, actions)
        )
        with (root / name).open("a") as stream:
            stream.write("max_shim_files = 1\n")
        config = load_config(root)
        assert [(a.id, a.paths) for a in config.verification.areas] == [("baseline", ("src",))]
        assert uncovered_roots(config) == []
