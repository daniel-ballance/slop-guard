import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "skills/slop-guard-setup/scripts/replay.py"
CHECK = """import sys
from app import double
if double(3) != 6:
    sys.exit("double is wrong")
"""


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    done = subprocess.run(
        ["git", *identity, *args], cwd=root, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def commit(root: Path, source: str) -> str:
    (root / "app.py").write_text(source, encoding="utf-8")
    git(root, "add", "app.py")
    git(root, "commit", "-q", "-m", "change")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    bad = commit(root, "def double(n):\n    return n + 2\n")
    commit(root, "def double(n):\n    return n * 2\n")
    (root / "check.py").write_text(CHECK, encoding="utf-8")
    return root, bad


def replay(root: Path, *args: str, command: tuple[str, ...] = (sys.executable, "-B", "check.py")):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, "--", *command],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_check_that_catches_the_old_bug_is_proven(project):
    root, bad = project
    before = git(root, "status", "--short", "--branch"), git(root, "worktree", "list")
    done = replay(root, "--bad", bad, "--copy", "check.py", "--expect", "double is wrong")
    assert (done.returncode, done.stderr) == (0, "")
    assert "fails as expected, exit 1\n    double is wrong\n" in done.stdout
    assert (git(root, "status", "--short", "--branch"), git(root, "worktree", "list")) == before


def test_a_check_that_passes_on_the_old_code_is_not_proven(project):
    root, bad = project
    (root / "check.py").write_text("import app\n", encoding="utf-8")
    done = replay(root, "--bad", bad, "--copy", "check.py", "--expect", "double is wrong")
    assert done.returncode == 1
    assert "passes on the old code" in done.stdout


def test_a_failure_for_another_reason_is_not_proven(project):
    root, bad = project
    done = replay(root, "--bad", bad, "--expect", "double is wrong")
    assert done.returncode == 1
    assert "without the expected text" in done.stdout


def test_a_check_that_fails_on_the_fix_is_not_proven(project):
    root, bad = project
    (root / "app.py").write_text("def double(n):\n    return 0\n", encoding="utf-8")
    done = replay(root, "--bad", bad, "--copy", "check.py", "--expect", "double is wrong")
    assert done.returncode == 1
    assert "working copy  NOT PROVEN" in done.stdout


def test_every_bad_commit_must_fail(project):
    root, bad = project
    good = git(root, "rev-parse", "HEAD")
    options = ("--copy", "check.py", "--expect", "double is wrong")
    done = replay(root, "--bad", bad, "--bad", good, *options)
    assert done.returncode == 1
    assert "fails as expected" in done.stdout
    assert "passes on the old code" in done.stdout


def test_a_copied_folder_replaces_the_old_one(project):
    root, bad = project
    (root / "checks").mkdir()
    (root / "checks/check.py").write_text(
        "import sys\nsys.path.insert(0, '.')\n" + CHECK, encoding="utf-8"
    )
    options = ("--copy", "checks", "--expect", "double is wrong")
    done = replay(root, "--bad", bad, *options, command=(sys.executable, "checks/check.py"))
    assert done.returncode == 0


@pytest.mark.parametrize(
    ("args", "command", "message"),
    [
        (("--bad", "missing"), None, "git rev-parse failed"),
        (("--copy", "nowhere.py"), None, "does not exist"),
        (("--copy", ".."), None, "inside the repository"),
        (("--copy", "."), None, "inside the repository"),
        ((), ("no-such-command",), "cannot run no-such-command"),
        ((), ("{root}/check.py",), "use relative paths"),
        (("--timeout", "0.2"), (sys.executable, "-c", "import time; time.sleep(20)"), "longer"),
    ],
)
def test_a_replay_that_cannot_run_says_so(project, args, command, message):
    root, bad = project
    filled = tuple(part.replace("{root}", str(root)) for part in command or ("true",))
    started = time.monotonic()
    done = replay(root, "--bad", bad, "--expect", "x", *args, command=filled)
    assert done.returncode == 2
    assert message in done.stderr
    assert time.monotonic() - started < 15


def test_blank_expected_text_is_refused(project):
    root, bad = project
    done = replay(root, "--bad", bad, "--expect", " ")
    assert done.returncode == 2
    assert "--expect needs text" in done.stderr
