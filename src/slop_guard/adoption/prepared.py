"""Restore fresh challenge copies at a stable path for absolute interpreter references."""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from slop_guard.adoption.replay import _checkout, _git

CACHE = "SLOP_GUARD_PREPARED"


@contextmanager
def checkout(top: Path, tip: str, *, reuse: bool) -> Generator[Path, None, None]:
    parent = os.environ.get(CACHE) if reuse else None
    with tempfile.TemporaryDirectory(prefix="guard-challenge-") as temp:
        copy = Path(parent or temp).resolve() / "candidate"
        copy.mkdir()
        try:
            _checkout(top, copy)
            _git(copy, "update-ref", "refs/remotes/origin/main", tip)
            yield copy
        finally:
            if parent is not None:
                shutil.rmtree(copy)


def _identity(copy: Path, steps: list[list[str]]) -> str:
    digest = hashlib.sha256(json.dumps(steps).encode())
    digest.update(_git(copy, "rev-parse", "HEAD", "origin/main"))
    digest.update(_git(copy, "ls-files", "--stage", "-z"))
    for name in sorted(copy.rglob("*")):
        path = name.relative_to(copy)
        if path.parts[0] == ".git" or not name.is_file():
            continue
        digest.update(os.fsencode(path) + b"\0")
        digest.update(str(name.stat().st_mode).encode())
        with name.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


@contextmanager
def snapshot(copy: Path, steps: list[list[str]]) -> Generator[bool, None, None]:
    """Save only successful preparation, before any positive command or injected edit."""
    if not steps or str(copy.parent) != os.environ.get(CACHE):
        yield False
        return
    start = time.monotonic()
    seed = copy.parent / _identity(copy, steps)
    if seed.exists():
        shutil.rmtree(copy)
        shutil.copytree(seed, copy, symlinks=True)
        sys.stdout.write(f"Guard preparation {time.monotonic() - start:.6f}s\n")
        yield True
    else:
        yield False
        start = time.monotonic()
        shutil.copytree(copy, seed, symlinks=True)
        sys.stdout.write(f"Guard preparation {time.monotonic() - start:.6f}s\n")
