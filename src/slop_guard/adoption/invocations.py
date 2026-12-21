"""Recognize simple runner prefixes and read local Python drivers without executing them."""

import ast
import contextlib

from slop_guard.adoption.inventory import Project, file_at
from slop_guard.adoption.stacks import MANAGERS

MAX_BYTES = 256_000
FLAGS = {"--quiet", "--locked", "--frozen", "--no-sync", "-q", "--"}
PYTHON = {"python", "python3"}


def invocation(command: list[str]) -> list[str]:
    args = command[:]
    prefixes = (m.prefix for group in MANAGERS.values() for m in group.values())
    prefix = next((p for p in prefixes if tuple(args[: len(p)]) == p), ())
    if prefix or args[:2] == ["uv", "run"]:
        args = args[len(prefix) if prefix else 2 :]
        while args and args[0] in FLAGS:
            args.pop(0)
    if not args or args[0].startswith("-"):
        return []
    args[0] = args[0].removeprefix("./").removeprefix(".venv/bin/")
    if args[0] in PYTHON:
        while args[1:2] in (["-I"], ["-B"]):
            args.pop(1)
        if args[1:2] == ["-m"] and args[2:3] == ["pytest"]:
            return args[2:]
    return args


def identity(args: list[str]) -> tuple[str, ...]:
    cmd = invocation(args)
    if not cmd or cmd[0] not in PYTHON | {"node", "sh", "bash"}:
        return tuple(cmd[:1])
    if cmd[1:2] == ["-m"] and cmd[2:]:
        return tuple(cmd[:3])
    if not cmd[1:] or cmd[1].startswith("-"):
        return ()
    return tuple(cmd[:2])


def script(project: Project, args: list[str]) -> ast.Module | None:
    cmd = invocation(args)
    if cmd and cmd[0] in PYTHON and cmd[1:] and cmd[1] in project.files:
        path = file_at(project.root, cmd[1])
        if path.stat().st_size <= MAX_BYTES:
            with contextlib.suppress(SyntaxError, ValueError):
                return ast.parse(path.read_bytes())
    return None
