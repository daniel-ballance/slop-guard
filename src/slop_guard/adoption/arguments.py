"""Command-line argument parser for the unified guard CLI."""

import argparse
from pathlib import Path
from typing import Never

from slop_guard.adoption import audit, rule_runner
from slop_guard.adoption.assessment import CATALOG

COMMANDS = {
    "assess": "Inspect project capabilities and static findings without running project code.",
    "adopt": "Create policy. Use --full for executable adoption and --plan to preview.",
    "migrate": "Relocate legacy Python policy from pyproject.toml to slop-guard.toml.",
    "resume": "Resume full adoption, run project checks and replay in a clean checkout.",
    "status": "Reconstruct adoption state. Pass --base to replay full receipts.",
    "next": "Show the next task, acceptance test and negative fixture.",
    "audit": "Check current policy and independently replay full receipts.",
    "upgrade": "Update the pin and jobs in an unmodified generated workflow.",
    "new": "Create a small Python, TypeScript or mixed starter in a new directory.",
    "check": "Run static checks for every detected engine.",
    "plan": "Show evidence required for the change.",
    "verify": "Execute project runners. Use an isolated environment.",
    "evidence": "Replay receipts without executing the project.",
    "rules": rule_runner.DESCRIPTION,
}
DAILY = {"check", "plan", "verify", "evidence"}


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise ValueError(message)


def _target(command: argparse.ArgumentParser, name: str) -> None:
    if name == "new":
        command.add_argument("path")
        for flag in ("python", "ts", "api", "postgres"):
            command.add_argument("--" + flag, action="store_true")
    else:
        command.add_argument("path", nargs="?", default=".")


def _adopt_options(command: argparse.ArgumentParser, name: str) -> None:
    command.add_argument("--plan", "--dry-run", action="store_true")
    command.add_argument("--github", action="store_true")
    command.add_argument("--agents", action="store_true", help="Create AGENTS.md if absent.")
    command.add_argument("--tasks", action="store_true", help="Add the named-check runner.")
    command.add_argument("--owner")
    command.add_argument("--profile", choices=("strict", "integrity"), default="strict")
    if name == "adopt":
        command.add_argument(
            "--full",
            action="store_true",
            help="Run project checks and replay. Use an isolated environment.",
        )


def _configure_command(command: argparse.ArgumentParser, name: str) -> None:
    if name == "migrate":
        command.add_argument("--plan", "--dry-run", action="store_true")
        command.add_argument(
            "--tasks",
            action="store_true",
            help="Convert a compatible Python runner to verification/run-guard.",
        )
        return
    if name != "new":
        command.add_argument("--base", help="Git base. Verification defaults to origin/main.")
    if name in {"verify", "evidence", "status", "audit", "next", "adopt", "resume"}:
        command.add_argument("--receipts", type=Path, help="Existing external directory.")
    if name in {"verify", "evidence", "plan"}:
        command.add_argument("--full", action="store_true")
        group = command.add_mutually_exclusive_group()
        group.add_argument("--nightly", action="store_true", help="Full plus named nightly checks.")
        group.add_argument("--profile")
    if name not in DAILY and name != "new":
        command.add_argument(
            "--package", action="append", default=[], help="Add a project capability package."
        )
    if name in {"adopt", "resume", "upgrade", "new"}:
        _adopt_options(command, name)
    if name == "audit":
        audit.add_options(command)
    if name == "next":
        command.add_argument("--after", choices=[item.id for item in CATALOG])


def build_parser() -> Parser:
    """Build the unified guard argument parser."""
    parser = Parser(prog="guard", description="Use guard python or guard ts for engine options.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, description in COMMANDS.items():
        if name == "rules":
            sub.add_parser(name, help=description, description=description, add_help=False)
            continue
        command = sub.add_parser(name, help=description, description=description)
        _target(command, name)
        command.add_argument("--json", action="store_true")
        _configure_command(command, name)
    return parser
