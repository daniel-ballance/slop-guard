# slop-guard

Deterministic structural guardrails, anti-gaming checks, and a zero-baseline git differential ratchet for agentic Python and TypeScript repositories.

## Overview

`slop-guard` enforces architectural, structural, and verification boundaries that traditional linters miss—and runs **isolated from the target repository's dependency graph and unapproved PR-head policy**, so a change cannot quietly weaken the rubric it is judged by.

- **Plain vs. base-anchored checks (`--base <ref>`):** Without `--base`, `check` scans the working tree under its local policy. With `--base <ref>`, policy (`slop-guard.toml`, `pyproject.toml`, `waivers.toml`), waivers, manifests, and inferred source/test root discovery are read from that commit unless an owner has approved the change (below); structural debt is compared against the merge base under that single policy so legacy debt may stay flat or shrink while new violations and metric regressions fail immediately.
- **Protected policy and configs (`--protect-configs`):** With `--base`, any addition, edit, or deletion of policy or waiver files blocks until an owner approves it. Adding `--protect-configs` extends protection to lockfiles, tool configurations, `conftest.py`, ignore files, and declared protected paths (including `scripts/check.sh`, `scripts/check.py`, and `.github` by default).
- **Owner approval (`slop-guard approve`) and first adoption:** An owner approves protected changes by running `slop-guard approve --base <ref>` at a terminal. It lists every protected path whose Git content or file mode differs from the base, and every inferred source or test root that is added, removed or changes kind, asks for a typed confirmation, and writes `slop-guard.approval`, a small file committed with the change and tied to exactly those entries. Each engine keeps its own table in that file, so a repository checked by both engines needs both `slop-guard approve` and `slop-guard-ts approve`. `check` reads it: with a matching record the protected changes stop blocking (every other rule still applies), the approved paths are printed to stderr and `config_changes_allowed`, and head policy applies to both scans so existing debt is grandfathered under the new policy. A further change to the Git content or mode of a protected file, or to the inferred roots, makes the record stop matching, and the change blocks again until it is re-approved; other edits do not. A record left over from an earlier change is ignored while nothing protected changes, and is reported as approving a different set of changes once something does. First adoption uses the same flow. The record makes approval visible and bound to what was reviewed. `approve` insists on a terminal and a typed reply, but it cannot tell who is typing and nothing stops someone who deliberately forges the file, so agent instructions must say agents never run `approve` or edit the record.
- **Fail-closed trust invariants:** Parse errors, shadow tool configs, escaping or in-repo symlinks, embedded git directories, tracked gitignored files, expired waivers, expired shims, and test-collection tampering (`allowed_pytest_hooks` is how Python repositories with existing pytest hooks adopt) are **never** grandfathered or waived.
- **Verification gates:** Static detection of test tampering is best-effort defence in depth; the backstops are entity-disabled JUnit XML gates (repeat `--junit` with matching `--min-tests` floors for zero skips and count reconciliation) and total-denominator mutation gates (`--mutmut-results` for Python, `--stryker-report` for TypeScript).
- **Polyglot support:** A single root `slop-guard.toml` can configure both `[python]` and `[ts]` in mixed monorepos.

## Repository Layout

- `src/slop_guard/` — Python 3.12+ engine (`packaging`-only core dependency, dogfooded against its own 350-LOC and zero-`#`-comment rules). Run it on a Python interpreter at least as new as the syntax of the code it scans, because it parses files with the running interpreter.
- `ts/` — TypeScript + optional React 19 + Svelte `<script lang="ts">` engine built on `oxc-parser` (Node 22.12+).
- `action.yml` and `ts/action.yml` — Isolated composite GitHub Actions for Python and TypeScript.
- `CONCEPT.md`, `SPEC_PYTHON.md`, `SPEC_TYPESCRIPT.md` — Verification pyramid blueprint and language specifications.
- `reference/` and `reference-ts/` — Full reference services exercising every verification tier (static, unit/property, live tmux + Playwright/CDP proof, mutation, and formal state checks).
- `skills/slop-guard-adopt/` and `skills/slop-guard-adopt-ts/` — Thin opt-in brownfield/greenfield adoption skills.

## Quickstart

### Python (`slop-guard`)

`slop-guard` requires Python 3.12+ and parses target code with the running interpreter, so choose a `--python` version at least as new as the syntax used by the repository being scanned (for example `3.12` for Python 3.12 code, or `3.15` for Python 3.15 syntax).

```bash
# Inspect layout and preview configuration
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard doctor .
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard init . --dry-run --github
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard init . --github

# Blocks on first adoption with guidance and the list of changed protected paths
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard check . --base origin/main --protect-configs

# An owner reviews the listed paths and records approval at a terminal; commit the record with the change
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard approve . --base origin/main
git add slop-guard.approval

# The protected changes no longer block, and the check lists the approved paths
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard check . --base origin/main --protect-configs

# List rules or explain one rule in detail
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard explain
```

### TypeScript / React / Svelte (`slop-guard-ts`)

```bash
# Build from a separate pinned checkout of slop-guard
cd ts && pnpm install --frozen-lockfile --ignore-scripts && pnpm run build

# Inspect layout and preview configuration
node dist/cli.js doctor /path/to/target
node dist/cli.js init /path/to/target --dry-run --github
node dist/cli.js init /path/to/target --github

# Blocks on first adoption with guidance and the list of changed protected paths
node dist/cli.js check /path/to/target --base origin/main --protect-configs

# An owner reviews the listed paths and records approval at a terminal; commit the record with the change
node dist/cli.js approve /path/to/target --base origin/main
git -C /path/to/target add slop-guard.approval

# The protected changes no longer block, and the check lists the approved paths
node dist/cli.js check /path/to/target --base origin/main --protect-configs

# List rules or explain one rule in detail
node dist/cli.js explain
```

### Polyglot Configuration (`slop-guard.toml`)

```toml
[python]
source_roots = ["packages/api/src"]
test_roots = ["packages/api/tests"]
max_file_loc = 350
max_function_loc = 60
max_nesting_depth = 4

[ts]
source_roots = ["packages/web/src"]
test_roots = ["packages/web/tests"]
react = false
max_file_loc = 350
max_function_loc = 60
max_nesting_depth = 4
```

### Isolated GitHub Actions Usage

Pin both composite actions to an immutable 40-character commit SHA of `daniel-ballance/slop-guard` (`ts/action.yml` expects `pnpm` and Node 22.12+ on the runner):

```yaml
- name: Python slop-guard
  uses: daniel-ballance/slop-guard@4a0660983b4987a537a64f4a4d12160fcb648abf # 0.3.0
  with:
    python-version: "3.12"
    base-ref: ${{ github.event.pull_request.base.sha }}
    protect-configs: "true"

- name: TypeScript slop-guard
  uses: daniel-ballance/slop-guard/ts@4a0660983b4987a537a64f4a4d12160fcb648abf # 0.3.0
  with:
    base-ref: ${{ github.event.pull_request.base.sha }}
    protect-configs: "true"
```

The workflows written by `init --github` need no approval input. A pull request that edits policy or a protected file is blocked until an owner runs `slop-guard approve` and the resulting `slop-guard.approval` is committed to it; the protected changes then stop blocking on the pull request and again on the push to `main`, and the run log lists every approved path. The generated push check guards policy and waiver files only; the wider protected set is checked on pull requests.

### Running Locally Without GitHub Actions

Repositories that use a local verification script as their merge gate can enforce the same trust boundary without GitHub Actions. See [`scripts/slop-guard.sh`](https://github.com/daniel-ballance/pi-packages/blob/main/scripts/slop-guard.sh) and [`scripts/mutation.sh`](https://github.com/daniel-ballance/pi-packages/blob/main/scripts/mutation.sh) in `daniel-ballance/pi-packages` for a worked example of this pattern:

1. **Build both engines from one pinned commit outside the checkout:** A wrapper script (such as `scripts/slop-guard.sh`) fetches a single reviewed `slop-guard` commit SHA into a cache directory outside the target repository (for example `${XDG_CACHE_HOME:-$HOME/.cache}/slop-guard/<commit>`), after unsetting `git rev-parse --local-env-vars` so Git hooks do not redirect the fetch. Build `ts/` with `pnpm install --frozen-lockfile --ignore-scripts && pnpm run build` under sanitized npm config (`NPM_CONFIG_USERCONFIG=/dev/null` and `NPM_CONFIG_GLOBALCONFIG=/dev/null`), and create the Python environment in place with `uv sync --project <tool-dir> --locked --no-dev --python <version>` using a Python interpreter at least as new as the repository's syntax. Because both engines live outside the checkout, the diff under review cannot alter the scanner judging it.
2. **Compare against the merge base:** Resolve the base commit with `git merge-base HEAD origin/main` (overridable via an environment variable such as `SLOP_GUARD_BASE`) and run both engines with `check <repo> --base "$base" --protect-configs`.
3. **Feed fresh JUnit and mutation reports with floors:** Have the repository's check script write JUnit XML reports to a temporary directory outside the checkout and pass repeated `--junit <file> --min-tests <floor>` arguments to each engine, and run an opt-in mutation script that writes `mutmut results --all true` and Stryker JSON reports and checks them with `--mutmut-results` / `--mutmut-min-score` and `--stryker-report` / `--stryker-min-score`. Protect the gate scripts in `protected_paths` / `extra_protected_paths` so lowering floors or editing the harness blocks.
4. **Leave approval to the owner:** Give the wrapper an `approve` subcommand that runs each engine's `approve <repo> --base "$base"`, and state in `AGENTS.md` that an agent shows the owner the blocked paths and asks them to run it, and never runs it or edits `slop-guard.approval` itself. The gate needs no approval flag or environment variable.

## Local Development Verification

```bash
# Python engine + docs
uv sync --locked
uv run --locked ruff check . && uv run --locked ruff format --check .
uv run --locked ty check && uv run --locked tach check && uv run --locked tach check-external
uv run --locked slop-guard check .
uv run --locked vulture src --min-confidence 85
uv run --locked rumdl check README.md AGENTS.md CONCEPT.md SPEC_PYTHON.md SPEC_TYPESCRIPT.md skills/slop-guard-adopt/SKILL.md skills/slop-guard-adopt-ts/SKILL.md
uv run --locked pytest

# TypeScript engine
cd ts && pnpm install --frozen-lockfile --ignore-scripts && pnpm run check

# TypeScript reference service (static + unit + live Playwright/tmux + Stryker + TLC)
cd reference-ts && pnpm install --frozen-lockfile && node scripts/check.ts --live --mutate --formal
```
