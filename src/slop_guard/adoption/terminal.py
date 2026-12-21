"""Check independent terminal commands by pane identity and exit status in a private server."""

import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from slop_guard.adoption.local import CheckError, FailureKind

FIELDS = {
    "budget_ms",
    "probe_delay_ms",
    "argv",
    "output",
    "contains",
    "exit",
    "timeout_ms",
    "resize",
    "interrupt_after",
}
DEFAULT_TIMEOUT = 5000
MAX_WAIT = 90_000
RESERVE_MS = 250
MAX_MARGIN_MS = 2000
MAX_EXIT = 255
DIMENSIONS = 2
POLL = 0.025
STATUS = "#{pane_id}:#{pane_dead}:#{pane_dead_status}:#{pane_dead_signal}"


DELAY = """import os, sys, time
time.sleep(int(sys.argv[1]) / 1000)
os.execvp(sys.argv[2], sys.argv[2:])
"""


class DeadlineExceededError(CheckError):
    """The selected pane was still live at the deadline."""


def automatic(case: dict) -> bool:
    return "budget_ms" in case and "timeout_ms" not in case


def timeout(case: dict, overhead_ms: int = 0) -> int:
    if automatic(case):
        margin = min(MAX_MARGIN_MS, RESERVE_MS + 3 * overhead_ms)
        return min(MAX_WAIT, case["budget_ms"] + margin)
    return case.get("timeout_ms", DEFAULT_TIMEOUT)


def _delay(case: dict, limit: int) -> bool:
    if "probe_delay_ms" not in case:
        return True
    delay = case["probe_delay_ms"]
    return (
        type(delay) is int
        and 0 < delay < limit
        and (not automatic(case) or delay <= case["budget_ms"])
    )


def _valid(case: dict) -> bool:
    argv = case.get("argv")
    size = case.get("resize", [120, 32])
    code = case.get("exit", 0)
    if automatic(case) and (
        type(case["budget_ms"]) is not int or not 0 < case["budget_ms"] <= MAX_WAIT - RESERVE_MS
    ):
        msg = f"Automatic terminal deadlines require budget_ms from 1 to {MAX_WAIT - RESERVE_MS}."
        raise ValueError(msg)
    limit = timeout(case)
    return (
        not case.keys() - FIELDS
        and isinstance(argv, list)
        and bool(argv)
        and all(isinstance(arg, str) and "\0" not in arg for arg in argv)
        and bool(argv[0])
        and type(code) is int
        and 0 <= code <= MAX_EXIT
        and type(limit) is int
        and 0 < limit <= MAX_WAIT
        and _delay(case, limit)
        and isinstance(size, list)
        and len(size) == DIMENSIONS
        and all(type(n) is int and n > 0 for n in size)
        and ("output" in case) != ("contains" in case)
        and all(
            isinstance(case.get(key, ""), str) for key in ("output", "contains", "interrupt_after")
        )
        and all(case.get(key, "ok").strip() for key in ("contains", "interrupt_after"))
    )


def validate(cases: object) -> None:
    if (
        not isinstance(cases, list)
        or not cases
        or not all(isinstance(case, dict) and _valid(case) for case in cases)
    ):
        msg = (
            "Declare terminal cases with argv, output or contains, optional exit, "
            "timeout_ms (1 to 90000), resize = [columns, rows], interrupt_after and "
            "a positive integer probe_delay_ms below timeout_ms. With automatic deadlines "
            "keep probe_delay_ms at or below budget_ms."
        )
        raise ValueError(msg)


@dataclass(frozen=True)
class Server:
    command: list[str]
    env: dict[str, str]
    root: Path | None = None

    def tmux(self, *args: str) -> str:
        result = subprocess.run(
            [*self.command, *args],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=self.env,
            cwd=self.root,
            check=False,
            timeout=5,
        )
        if result.returncode:
            msg = f"tmux {args[0]} failed. {result.stderr.strip()}"
            raise ValueError(msg)
        return result.stdout.rstrip("\n")

    def screen(self, pane: str) -> str:
        return self.tmux("capture-pane", "-p", "-J", "-S", "-", "-t", pane)

    def wait(self, pane: str, until: float, interrupt: str) -> int:
        while time.monotonic() < until:
            identity, dead, status, signal = self.tmux(
                "display-message", "-p", "-t", pane, STATUS
            ).split(":")
            if identity != pane:
                msg = "Lost the selected terminal pane."
                raise ValueError(msg)
            if dead == "1":
                if interrupt:
                    msg = "Command exited before the requested terminal interrupt."
                    raise ValueError(msg)
                return int(status) if status else 128 + int(signal)
            if interrupt and interrupt in self.screen(pane):
                self.tmux("send-keys", "-t", pane, "C-c")
                interrupt = ""
            time.sleep(POLL)
        msg = "terminal deadline exceeded"
        raise DeadlineExceededError(FailureKind.CONTRACT_MISMATCH, msg)

    def check(self, case: dict, end: float) -> None:
        command = "exec " + shlex.join(case["argv"])
        pane = self.tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "guard:", command)
        until = min(end, time.monotonic() + case.get("timeout_ms", DEFAULT_TIMEOUT) / 1000)
        if "resize" in case:
            width, height = case["resize"]
            self.tmux("resize-window", "-t", pane, "-x", str(width), "-y", str(height))
        try:
            code = self.wait(pane, until, case.get("interrupt_after", ""))
        except DeadlineExceededError as exc:
            msg = f"{exc} (timeout_ms {case.get('timeout_ms', DEFAULT_TIMEOUT)})."
            raise DeadlineExceededError(exc.kind, msg) from exc
        text = self.screen(pane)
        if code != case.get("exit", 0) or (
            text != case["output"].rstrip("\n")
            if "output" in case
            else case["contains"] not in text
        ):
            msg = f"Terminal result mismatch. Exit {code}."
            if os.getenv("SLOP_GUARD_CHALLENGE") != "terminal":
                msg += f" Screen {text[-1000:]!r}"
            raise CheckError(FailureKind.CONTRACT_MISMATCH, msg)

    def calibrated(self, case: dict) -> dict:
        control = {"argv": [sys.executable, "-I", "-S", "-c", "pass"], "output": ""}
        if "resize" in case:
            control["resize"] = case["resize"]
        start = time.monotonic()
        self.check(control, start + DEFAULT_TIMEOUT / 1000)
        overhead = math.ceil((time.monotonic() - start) * 1000)
        limit = timeout(case, overhead)
        sys.stdout.write(f"Terminal overhead {overhead} ms, deadline {limit} ms\n")
        return {**case, "timeout_ms": limit}


@contextmanager
def _server(root: Path | None) -> Generator[Server, None, None]:
    binary = shutil.which("tmux")
    if binary is None:
        msg = "Install tmux to run terminal journeys."
        raise FileNotFoundError(msg)
    env = dict(os.environ)
    for key in ("TMUX", "TMUX_PANE", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="sg-pty-") as folder:
        server = Server([binary, "-S", str(Path(folder) / "s"), "-f", os.devnull], env, root)
        server.tmux("new-session", "-d", "-s", "guard", "-x", "120", "-y", "32", "sleep 120")
        try:
            server.tmux("set-option", "-g", "default-shell", "/bin/sh")
            server.tmux("set-option", "-g", "remain-on-exit", "on")
            server.tmux("set-option", "-g", "remain-on-exit-format", "")
            yield server
        finally:
            server.tmux("kill-server")


def run(cases: list[dict], *, root: Path | None = None) -> None:
    with _server(root) as server:
        ready = [server.calibrated(case) if automatic(case) else case for case in cases]
        end = time.monotonic() + MAX_WAIT / 1000
        for case in ready:
            server.check(case, end)


def _delayed(case: dict, ms: int) -> dict:
    return {**case, "argv": [sys.executable, "-I", "-c", DELAY, str(ms), *case["argv"]]}


def _slow(root: Path, case: dict) -> None:
    try:
        run([_delayed(case, case["probe_delay_ms"])], root=root)
    except CheckError as exc:
        msg = f"Slow valid terminal control failed. Check probe_delay_ms and timeout_ms. {exc}"
        raise CheckError(FailureKind.FAILED_CONTROL, msg) from exc


def _hang(root: Path, case: dict) -> None:
    try:
        run([_delayed(case, case.get("timeout_ms", DEFAULT_TIMEOUT) + 1000)], root=root)
    except DeadlineExceededError:
        return
    except CheckError as exc:
        msg = f"Expected terminal deadline exceeded. {exc}"
        raise CheckError(FailureKind.WRONG_FAILURE, msg) from exc
    msg = "A delayed terminal command passed beyond its deadline."
    raise CheckError(FailureKind.MISSED_DEFECT, msg)


def challenge(root: Path, case: dict) -> None:
    """Overlap the two real waits on independent private servers, preserving error order."""
    if automatic(case):
        with _server(root) as server:
            case = server.calibrated(case)
    with ThreadPoolExecutor(max_workers=2) as pool:
        hang = pool.submit(_hang, root, case)
        slow = pool.submit(_slow, root, case)
        slow.result()
        hang.result()
