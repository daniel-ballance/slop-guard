"""Run in a disposable job. Test the original public names from outside the source tree."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def _run(cwd: Path, *command: str) -> None:
    env = {**os.environ}
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "NODE_PATH", "UV_PROJECT_ENVIRONMENT"):
        env.pop(key, None)
    subprocess.run(command, cwd=cwd, env=env, check=True, timeout=120, stdin=subprocess.DEVNULL)


def _command(folder: Path, name: str) -> None:
    if not re.fullmatch(r"[\w][\w.+-]*", name):
        msg = f"Review unsupported command name {name!r}"
        raise ValueError(msg)
    path = folder / name
    if not path.is_file():
        msg = f"Missing installed command {name!r}"
        raise FileNotFoundError(msg)
    _run(folder.parent, str(path), "--help")


def _wheel(
    work: Path, imports: list[str], commands: list[str], interpreter: str = sys.executable
) -> None:
    _run(work, "uv", "build", "--wheel", "--no-sources", "--out-dir", "dist", str(Path.cwd()))
    (wheel,) = (work / "dist").glob("*.whl")
    _run(work, "uv", "venv", "--python", interpreter, "consumer")
    folder = work / "consumer" / "bin"
    python = str(folder / "python")
    _run(work, "uv", "pip", "install", "--python", python, str(wheel))
    for module in imports:
        _run(work, python, "-I", "-c", "import sys; __import__(sys.argv[1])", module)
    for name in commands:
        _command(folder, name)


def _package(work: Path, imports: list[str], commands: list[str]) -> None:
    _run(Path.cwd(), "npm", "pack", "--ignore-scripts", "--pack-destination", str(work))
    (package,) = work.glob("*.tgz")
    (work / "package.json").write_text('{"private":true}', encoding="utf-8")
    _run(work, "npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", str(package))
    for module in imports:
        _run(work, "node", "--input-type=module", "-e", "await import(process.argv[1])", module)
    for name in commands:
        _command(work / "node_modules" / ".bin", name)


def check_installed(interpreter: str = sys.executable) -> None:
    engine, imports, commands = json.loads(sys.argv[1])
    with tempfile.TemporaryDirectory() as folder:
        if engine == "python":
            _wheel(Path(folder), imports, commands, interpreter)
        elif engine == "ts":
            _package(Path(folder), imports, commands)
        else:
            msg = f"Unknown consumer engine {engine!r}."
            raise ValueError(msg)
