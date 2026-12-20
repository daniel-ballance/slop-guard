---
name: slop-guard-adopt-ts
description: Progressively adopt slop-guard-ts in a greenfield or brownfield TypeScript (and optional React) repository with isolated execution and PR-boundary CODEOWNERS review.
---

# Adopting `slop-guard-ts`

Follow this staged workflow so the first PR stays green with zero legacy code rewrites. Never add `slop-guard-ts` to the target repository's `package.json` or lockfile; build it from a separate pinned checkout of `daniel-ballance/slop-guard` at `8772c6d4ec6c654a7471944244cf9d927808fcd1`:

```bash
(cd "$SLOP_GUARD_DIR/ts" && pnpm install --frozen-lockfile --ignore-scripts && pnpm run build)
SLOP_GUARD_TS="$SLOP_GUARD_DIR/ts/dist/cli.js"
```

## 1. Inspect the Repository First (Read-Only)

```bash
node "$SLOP_GUARD_TS" doctor .
```

Check `workspaces`, `source_roots`, `test_roots`, `lockfile` (dual `pnpm-lock.yaml` + `package-lock.json` requires `authoritative_lockfile`; for a workspace member, run from the enclosing workspace root), `react` (`detected` vs. `enabled`), `unsupported` files, and `unscanned` code files.

## 2. Preview and Initialize

```bash
node "$SLOP_GUARD_TS" init . --dry-run --github
node "$SLOP_GUARD_TS" init . --github
```

Pass `--react` only if the repository ships React UI code. `init` writes `[ts]` into `slop-guard.toml` (preserving `[python]` if present) and creates `.github/workflows/slop-guard-ts.yml` pinned by 40-char commit SHA. In a Git repo, `init` inventories tracked package entry points into `source_roots`, tracked tool configurations into `extra_allowed_tool_configs`, and compiler-excluded declarations imported with `?raw` into `exclude_paths` and `extra_protected_paths`. Review every generated path and keep only role paths (`domain_paths`, `ui_paths`, `hooks_paths`, `bootstrap_paths`) that match real files (`empty-role-path` blocks vacuous paths).

## 3. Run the Differential Check

```bash
node "$SLOP_GUARD_TS" check . --base origin/main
```

With `--base`, both the merge base and working tree are scanned under the new working-tree policy so legacy debt is grandfathered immediately while new violations fail. Fix any blocking findings (`syntax-error`, `no-shadow-tool-config`, `conflicting-lockfiles`, `tracked-gitignored-file`, `shim-retirement-due`, `waiver-expired`, `missing-src-tree`); run `node "$SLOP_GUARD_TS" explain <rule>` for remediation details. Any semantic weakening of an existing policy appears as a non-blocking `Notice  Policy weakened` section for PR review.

## 4. Wire JUnit, Stryker Mutation, and Two-Job CI Gates

Static detection of test skips, early exits, and source reads is best-effort; JUnit and mutation gates are the backstops. Generate fresh reports outside the checkout and pass repeated `--junit` and `--min-tests` pairs (Vitest or `node:test`) plus `--stryker-report` and `--stryker-min-score`:

```bash
node "$SLOP_GUARD_TS" check . --base origin/main \
  --junit "$REPORTS/unit.xml" --min-tests 1 \
  --stryker-report "$REPORTS/mutation.json" --stryker-min-score 0.80
```

* **Job 1 (Trusted Static):** Run `daniel-ballance/slop-guard/ts@4a0660983b4987a537a64f4a4d12160fcb648abf` with `pnpm/action-setup` and `base-ref` set to the PR base SHA. Never load `uses: ./ts` from a PR checkout.
* **Job 2 (Project Execution):** Run `pnpm install --frozen-lockfile`, `tsc`, `oxlint --type-aware --deny-warnings`, `oxfmt --check`, `knip`, and tests emitting JUnit XML; layer in `domain_paths`, `layer_rules`, live verification, and Tier 3 Stryker mutation testing in follow-up PRs.
* Protect `slop-guard.toml`, `waivers.toml`, `scripts/check.*`, `src/_shims/**`, and `.github/**` via `.github/CODEOWNERS` so rubric changes are reviewed once at PR merge time.

## 5. Optional Model Conformance

For a critical state machine, use a reviewed guard revision supporting `--conformance-report` and follow the [report contract](../../README.md#version-1-report-contract) and [TypeScript reference](../../SPEC_TYPESCRIPT.md#order-conformance). Protect `verification/` and the adapter in `.github/CODEOWNERS` and include new TypeScript scripts in the scanned roots. Replay through the service, exercise independent command sequences, and include negative fixtures for known failure modes. Document external assumptions such as recipient deduplication. Generate fresh evidence outside the checkout, pass `--conformance-report "$REPORTS/conformance.json"` to the differential check, and regenerate the graph in formal CI.

## Change verification after static adoption

Use a reviewed scanner revision that supports `plan`, `verify`, and `evidence`. Compare the strict and `--profile integrity` dry runs before selecting conventions. Review the exact proposed contents, root coverage, and warnings with the owner in the PR.

Follow the [verification contract](../../VERIFICATION.md) for project-specific runners, named acceptance cases, coverage, and CI isolation. Run `plan . --base origin/main` before execution, run `verify` in an isolated project job, and run `evidence` with the same base and settings in a clean independent job. Report missing evidence and any untested behavior.
