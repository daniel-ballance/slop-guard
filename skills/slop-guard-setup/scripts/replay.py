"""Prove a check: it must pass on the fix and fail on the old code for the expected reason."""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

GIT_LOCATION = frozenset(
    {"GIT_COMMON_DIR", "GIT_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX"}
    | {"GIT_WORK_TREE", "VIRTUAL_ENV"}
)
TAIL_LINES = 40
MATCH_LINES = 3


class ReplayError(Exception):
    """The replay could not run, so it proves nothing either way."""


def clean_env() -> dict[str, str]:
    """Drop variables that would point the old copy back at the working copy."""
    return {key: value for key, value in os.environ.items() if key not in GIT_LOCATION}


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=clean_env(), capture_output=True, text=True, check=False
    )
    if done.returncode:
        message = f"git {args[0]} failed: {done.stderr.strip()}"
        raise ReplayError(message)
    return done.stdout.strip()


def run(command: Sequence[str], cwd: Path, seconds: float) -> tuple[int, str]:
    """Run the check and stop everything it started when it ends or runs out of time."""
    with tempfile.TemporaryFile() as sink:
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                env=clean_env(),
                stdin=subprocess.DEVNULL,
                stdout=sink,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as error:
            message = f"cannot run {command[0]}: {error.strerror}"
            raise ReplayError(message) from error
        try:
            code = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired as error:
            message = f"the check took longer than {seconds:g} seconds"
            raise ReplayError(message) from error
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (PermissionError, ProcessLookupError):
                process.poll()
            process.wait()
        sink.seek(0)
        return code, sink.read().decode("utf-8", errors="replace")


def check_paths(root: Path, names: Sequence[str]) -> list[Path]:
    """Return each copied path relative to the repository."""
    found: list[Path] = []
    for name in names:
        source = Path(os.path.normpath(Path.cwd() / name))
        if not source.exists():
            message = f"{name} does not exist"
            raise ReplayError(message)
        if source == root or not source.is_relative_to(root):
            message = f"{name} must be a path inside the repository"
            raise ReplayError(message)
        found.append(source.relative_to(root))
    return found


def old_copy(root: Path, commit: str, copies: Sequence[Path], target: Path) -> None:
    """Check out the old commit elsewhere and add only the check to it."""
    git(root, "clone", "--quiet", "--shared", "--no-checkout", str(root), str(target))
    git(target, "checkout", "--quiet", "--detach", commit)
    for path in copies:
        source, destination = root / path, target / path
        if destination.is_dir() and not destination.is_symlink():
            shutil.rmtree(destination)
        else:
            destination.unlink(missing_ok=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, destination, symlinks=True)
        else:
            shutil.copy2(source, destination)


def report(label: str, verdict: str, output: str = "") -> None:
    print(f"{label:<12}  {verdict}")
    for line in output.splitlines()[-TAIL_LINES:]:
        print(f"    {line}")


def replay(options: argparse.Namespace) -> bool:
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel")).resolve()
    if any(str(root) in part for part in options.command):
        message = "use relative paths: an absolute path would test the working copy twice"
        raise ReplayError(message)
    copies = check_paths(root, options.copy)
    commits = [git(root, "rev-parse", "--verify", f"{name}^{{commit}}") for name in options.bad]
    code, output = run(options.command, root, options.timeout)
    proven = code == 0
    report(
        "working copy", "pass" if proven else f"NOT PROVEN: exit {code}", "" if proven else output
    )
    for commit in commits:
        with tempfile.TemporaryDirectory(prefix="replay-") as raw:
            target = Path(raw) / "old"
            old_copy(root, commit, copies, target)
            code, output = run(options.command, target, options.timeout)
        if code == 0:
            proven = False
            report(commit[:12], "NOT PROVEN: the check passes on the old code", output)
        elif options.expect not in output:
            proven = False
            report(commit[:12], f"NOT PROVEN: exit {code} without the expected text", output)
        else:
            found = [line for line in output.splitlines() if options.expect in line]
            report(commit[:12], f"fails as expected, exit {code}", "\n".join(found[:MATCH_LINES]))
    return proven


def parse(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bad", action="append", required=True, metavar="COMMIT")
    parser.add_argument("--copy", action="append", default=[], metavar="PATH")
    parser.add_argument("--expect", required=True, metavar="TEXT")
    parser.add_argument("--timeout", type=float, default=600, metavar="SECONDS")
    parser.add_argument("command", nargs="+", help="the check, after --")
    options = parser.parse_args(argv)
    if not options.expect.strip():
        parser.error("--expect needs text that only the right failure prints")
    return options


def main(argv: Sequence[str]) -> int:
    options = parse(argv)
    try:
        proven = replay(options)
    except ReplayError as error:
        print(f"replay.py: {error}", file=sys.stderr)
        return 2
    print("proven" if proven else "not proven")
    return 0 if proven else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
