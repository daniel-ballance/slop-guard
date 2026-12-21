"""Run a fixed project-side helper from the scanner selected for verification."""

import sys

from slop_guard.adoption import adapter, consumer, launchers, local


def launcher(task: str) -> str:
    return launchers.runtime_launcher(task)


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
