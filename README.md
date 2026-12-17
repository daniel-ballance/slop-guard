# slop-guard

Deterministic structural guardrails, anti-gaming checks, and a zero-baseline git differential ratchet for agentic Python and TypeScript repositories.

## Overview

`slop-guard` enforces architectural, structural, and verification boundaries that traditional linters miss—and runs **isolated from the target repository's dependency graph and PR-head configuration** so an automated agent cannot weaken its own rubric.

- **Zero-baseline differential ratchet (`--base <ref>`):** Legacy violations in brownfield repos are grandfathered 1-to-1 at their current ceilings and can only stay flat or shrink. New violations and metric regressions fail immediately.
- **Immutable policy reads (`--policy-ref <ref>`):** Policy (`slop-guard.toml`, `pyproject.toml`, `waivers.toml`) and default source-root discovery are read from the base commit, never the PR head.
- **Fail-closed trust invariants:** Parse errors, shadow tool configs, escaping or in-repo symlinks, embedded git directories, tracked gitignored files, expired waivers, expired shims, and unauthorized protected-config edits (`--protect-configs`) are **never** grandfathered.
- **Verification gates:** Structural, entity-disabled JUnit XML test gates (zero skips, count reconciliation, test-count floor) plus total-denominator mutation gates (`mutmut` for Python, `Stryker` for TypeScript).
- **Polyglot support:** A single root `slop-guard.toml` can configure both `[python]` and `[ts]` in mixed monorepos.

## Repository Layout

- `src/slop_guard/` — Python 3.12+ engine (`packaging`-only core dependency, dogfooded against its own 350-LOC and zero-`#`-comment rules).
- `ts/` — TypeScript + optional React 19 + Svelte `<script lang="ts">` engine built on `oxc-parser`.
- `action.yml` and `ts/action.yml` — Isolated composite GitHub Actions for Python and TypeScript.
- `CONCEPT.md`, `SPEC_PYTHON.md`, `SPEC_TYPESCRIPT.md` — Verification pyramid blueprint and language specifications.
- `reference/` and `reference-ts/` — Full reference services exercising every verification tier (static, unit/property, live tmux + Playwright/CDP proof, mutation, and formal state checks).
- `skills/slop-guard-adopt/` and `skills/slop-guard-adopt-ts/` — Thin opt-in brownfield/greenfield adoption skills.

## Quickstart

### Python (`slop-guard`)

```bash
uvx --from git+https://github.com/daniel-ballance/slop-guard slop-guard doctor .
uvx --from git+https://github.com/daniel-ballance/slop-guard slop-guard init . --dry-run --github
uvx --from git+https://github.com/daniel-ballance/slop-guard slop-guard check . --base origin/main --policy-ref origin/main --protect-configs
uvx --from git+https://github.com/daniel-ballance/slop-guard slop-guard explain
```

### TypeScript / React / Svelte (`slop-guard-ts`)

```bash
cd ts && pnpm install --frozen-lockfile && pnpm run build
node dist/cli.js doctor /path/to/target
node dist/cli.js init /path/to/target --dry-run --github
node dist/cli.js check /path/to/target --base origin/main --policy-ref origin/main --protect-configs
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

Pin both composite actions to an immutable 40-character commit SHA of `daniel-ballance/slop-guard`:

```yaml
- name: Python slop-guard
  uses: daniel-ballance/slop-guard@abc26aaa577d0a17653c937bc291f396dab2623f # v0.1.0
  with:
    python-version: "3.12"
    base-ref: ${{ github.event.pull_request.base.sha }}
    policy-ref: ${{ github.event.pull_request.base.sha }}
    protect-configs: "true"

- name: TypeScript slop-guard
  uses: daniel-ballance/slop-guard/ts@abc26aaa577d0a17653c937bc291f396dab2623f # v0.1.0
  with:
    base-ref: ${{ github.event.pull_request.base.sha }}
    policy-ref: ${{ github.event.pull_request.base.sha }}
    protect-configs: "true"
```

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
cd ts && pnpm install --frozen-lockfile && pnpm run check

# TypeScript reference service (static + unit + live Playwright/tmux + Stryker + TLC)
cd reference-ts && pnpm install --frozen-lockfile && node scripts/check.ts --live --mutate --formal
```
