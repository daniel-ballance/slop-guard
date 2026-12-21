"""Restore fresh challenge copies at a stable path and remember trials that passed."""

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
TRIALS = "SLOP_GUARD_TRIALS"
OFF = "off"
KEPT = 256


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
    digest.update(_content(copy))
    return digest.hexdigest()


def _content(copy: Path) -> bytes:
    digest = hashlib.sha256()
    for name in sorted(copy.rglob("*")):
        path = name.relative_to(copy)
        if path.parts[0] == ".git" or not name.is_file():
            continue
        digest.update(os.fsencode(path) + b"\0")
        digest.update(str(name.stat().st_mode).encode())
        with name.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.digest()


def record(copy: Path, scope: object) -> Path | None:
    """Name the note for one trial of these exact files, or nothing when reuse is off."""
    folder = os.environ.get(TRIALS, OFF)
    if folder == OFF or not Path(folder).is_absolute():
        return None
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True).encode())
    digest.update(_content(copy))
    return Path(folder) / digest.hexdigest()


def remembered(note: Path | None) -> str:
    try:
        return note.read_text(encoding="utf-8") if note else ""
    except (OSError, ValueError):
        return ""


def remember(note: Path | None, summary: str) -> None:
    if note is None or not summary:
        return
    try:
        note.parent.mkdir(parents=True, exist_ok=True)
        notes = sorted(note.parent.iterdir(), key=lambda path: path.stat().st_mtime)
        for old in notes[: max(0, len(notes) - KEPT)]:
            old.unlink()
        note.write_text(summary, encoding="utf-8")
    except OSError:
        return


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
