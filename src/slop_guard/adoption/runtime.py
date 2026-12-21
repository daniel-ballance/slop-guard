"""Run a fixed project-side helper from the scanner selected for verification."""

import sys

from slop_guard.adoption import adapter, consumer, local


def launcher(task: str) -> str:
    return f'''"""Use the Slop Guard runtime selected by the verification job."""
import os
import sys

args = ["{task}", sys.executable, *sys.argv[1:]]
if python := os.getenv("SLOP_GUARD_SCANNER_PYTHON"):
    os.execv(python, [python, "-I", "-m", "slop_guard.adoption.runtime", *args])
guard = os.getenv("SLOP_GUARD_LAUNCHER", "guard")
os.execvp(guard, [guard, "runtime", *args])
'''


def main() -> int:
    task, python = sys.argv[1:3]
    del sys.argv[1:3]
    if task == "local":
        return local.run_local()
    if task == "installed":
        consumer.check_installed(python)
    elif task == "runner":
        adapter.run_checks()
    else:
        msg = f"Unknown verification helper {task!r}."
        raise ValueError(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
