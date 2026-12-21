"""Prepare extra fresh copies so the constant trial can try several changes at once."""

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from slop_guard.adoption.replay import _checkout, _git
from slop_guard.git import GitTrustError

KEY = "jobs"
DEFAULT = 4
MAX = 8
SERIAL = (
    "Constant trial ran one change at a time. The CI command failed when {count} fresh "
    "copies ran it together. Set jobs = 1 in [{engine}.ci] to skip this check.\n"
)
TOGETHER = "Constant trial ran in {count} fresh copies at once.\n"


def jobs(case: dict) -> int:
    return case.get(KEY, min(DEFAULT, os.cpu_count() or 1))


def valid(value: object) -> bool:
    return type(value) is int and 0 < value <= MAX


@dataclass(frozen=True)
class Source:
    top: Path
    tip: str
    relative: Path
    engine: str

    def make(self, copy: Path, ready: Callable[[Path], None]) -> Path | None:
        try:
            copy.mkdir()
            _checkout(self.top, copy)
            _git(copy, "update-ref", "refs/remotes/origin/main", self.tip)
            ready(copy / self.relative)
        except (ValueError, OSError, GitTrustError, subprocess.TimeoutExpired):
            return None
        return copy / self.relative


@contextmanager
def spares(
    source: Source,
    main: Path,
    count: int,
    ready: Callable[[Path], None],
    passes: Callable[[Path], bool],
) -> Generator[list[Path], None, None]:
    """Yield prepared copies beside main, only when all of them pass the same CI together."""
    if count <= 1:
        yield []
        return
    with ExitStack() as stack:
        folders = [
            Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="guard-worker-"))).resolve()
            / "candidate"
            for _ in range(count - 1)
        ]
        with ThreadPoolExecutor(max_workers=len(folders)) as executor:
            made = executor.map(lambda copy: source.make(copy, ready), folders)
            roots = [root for root in made if root is not None]
        if roots:
            with ThreadPoolExecutor(max_workers=len(roots) + 1) as executor:
                together = list(executor.map(passes, [main, *roots]))
            if all(together):
                sys.stdout.write(TOGETHER.format(count=len(roots) + 1))
            else:
                sys.stdout.write(SERIAL.format(count=len(roots) + 1, engine=source.engine))
                roots = []
        yield roots
