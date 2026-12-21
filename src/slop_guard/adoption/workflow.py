"""Generate isolated static, project execution and receipt replay jobs."""

import re
import shlex

from slop_guard.adoption.inventory import WORKFLOW, Project, read
from slop_guard.adoption.stacks import DEFAULTS, Manager

HEADER = """name: Slop Guard
on: [pull_request]
permissions:
  contents: read
env:
  BASE_SHA: ${{ github.event.pull_request.base.sha }}
  SLOP_GUARD_PIN: %s
jobs:
"""
CHECKOUT = """    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          path: candidate
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          repository: daniel-ballance/slop-guard
          ref: ${{ env.SLOP_GUARD_PIN }}
          path: scanner
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951
        with:
          version: "0.13.15"
          enable-cache: false
"""
NODE = """      - uses: pnpm/action-setup@73e46992e05b19abd31f2f3c20e0e7370d762115
        with:
          version: "12.29.0"
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce
        with:
          node-version: "26"
          package-manager-cache: false
"""
UPLOAD = """      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
        if: always()
        with:
          name: guard-%s
          path: ${{ runner.temp }}/%s.json
          if-no-files-found: error
"""
DOWNLOAD = """      - uses: actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093
        with:
          name: guard-%s
          path: ${{ runner.temp }}
"""


def _command(engine: str, step: str) -> str:
    args = "" if step == "check" else f' --full --receipt "$RUNNER_TEMP/{engine}.json"'
    return f'      - run: scanner/bin/guard {engine} {step} candidate --base "$BASE_SHA"{args}\n'


def _prepare(manager: Manager | None) -> str:
    if not manager or not manager.install:
        return ""
    steps = [manager.install]
    if manager.bootstrap:
        steps = [manager.bootstrap, manager.check, *steps]
    return "".join(
        f"      - run: {shlex.join(command)}\n        working-directory: candidate\n"
        for command in steps
    )


def workflow(pin: str, project: Project, ready: set[str], *, legacy: bool = False) -> str:
    engines = project.engines
    if not re.fullmatch("[0-9a-f]{40}", pin):
        msg = "Generate CI using bin/guard with a reviewed SLOP_GUARD_PIN."
        raise ValueError(msg)
    setup = CHECKOUT + (NODE if "ts" in engines else "")
    contents = HEADER % f'"{pin}"' + "  static:\n" + setup
    contents += "".join(_command(engine, "check") for engine in engines)
    if not ready:
        return contents
    needs = ["static"]
    replay = ""
    for engine in sorted(ready):
        needs.append("execute-" + engine)
        contents += f"  execute-{engine}:\n" + setup
        contents += _prepare(DEFAULTS[engine] if legacy else project.manager(engine))
        contents += _command(engine, "verify") + UPLOAD % (engine, engine)
        replay += DOWNLOAD % engine + _command(engine, "evidence")
    check = '      - run: test "$RESULTS" = ' + ",".join(["success"] * len(needs)) + "\n"
    check += "        env:\n          RESULTS: ${{ join(needs.*.result, ',') }}\n"
    return (
        contents
        + f"  reconcile:\n    if: always()\n    needs: [{', '.join(needs)}]\n"
        + setup
        + check
        + replay
    )


def managed(project: Project, existing: str) -> set[str] | None:
    match = re.search('^  SLOP_GUARD_PIN: "([0-9a-f]{40})"$', existing, re.MULTILINE)
    ready = {engine for engine in project.engines if f"  execute-{engine}:" in existing}
    if match and existing in (
        workflow(match[1], project, ready),
        workflow(match[1], project, ready, legacy=True),
    ):
        return ready
    return None


def owners(project: Project, owner: str, warnings: list[str]) -> dict[str, str]:
    paths = [
        "/.github/",
        "/AGENTS.md",
        "/tests/acceptance/",
        "/slop-guard.toml",
        "/waivers.toml",
        "/verification/",
        "/scripts/",
        "**/_shims/",
        "pyproject.toml",
        "uv.lock",
        "package.json",
        "pnpm-lock.yaml",
        "package-lock.json",
        "poetry.lock",
    ]
    if not re.fullmatch(r"@[\w-]+(?:/[\w-]+)?", owner, re.ASCII):
        msg = "Supply --owner @user or @org/team."
        raise ValueError(msg)
    content = "".join(f"{path} {owner}\n" for path in paths)
    for path in (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"):
        if path in project.files:
            if content not in read(project.root, path):
                warnings.append(f"Review existing {path} and merge applicable entries:\n{content}")
            return {}
    return {".github/CODEOWNERS": content}


def github(
    project: Project, pin: str, ready: set[str], warnings: list[str], *, upgrade: bool
) -> dict[str, str]:
    proposed = workflow(pin, project, ready)
    existing = read(project.root, WORKFLOW)
    if proposed == existing:
        return {}
    if WORKFLOW in project.files:
        previous = managed(project, existing)
        if not upgrade or previous is None or not previous <= ready:
            warnings.append(
                f"Kept {WORKFLOW}. Review changes manually or upgrade an unmodified template."
            )
            return {}
    warnings.append(
        "Require static checks and owner reviews in branch rules. Verify runner isolation."
    )
    if ready:
        warnings.append(
            "Require reconcile too. Review locked install commands and CI runtime versions."
        )
    return {WORKFLOW: proposed}
