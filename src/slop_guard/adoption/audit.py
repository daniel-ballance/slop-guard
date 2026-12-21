"""Apply opt-in completion requirements to replayed adoption evidence."""

import argparse

from slop_guard.adoption.progress import Progress


def add_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--require-complete",
        action="store_true",
        help=(
            "Fail unless full replay passes, shipped interfaces are verified and every "
            "selected capability has evidence, including deferred controls."
        ),
    )
    command.add_argument(
        "--require-local",
        action="store_true",
        help=(
            "Fail while full replay, local work, rule rationale or shipped interfaces "
            "remain. Deferred owner and external decisions are not checked."
        ),
    )


def exit_code(args: argparse.Namespace, state: Progress, code: int) -> int:
    require_complete = getattr(args, "require_complete", False)
    require_local = getattr(args, "require_local", False)
    if (require_complete and not state["complete"]) or (
        require_local and not state["local_complete"]
    ):
        return max(code, 1)
    return code
