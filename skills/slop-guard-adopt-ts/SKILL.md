---
name: slop-guard-adopt-ts
description: Progressively adopt slop-guard-ts in a greenfield or brownfield TypeScript (and optional React) repository with isolated execution and owner-approved policy changes.
---

# Adopting `slop-guard-ts`

Follow this staged workflow so the first PR stays green with zero legacy code rewrites. Never add `slop-guard-ts` to the target repository's `package.json` or lockfile; build it from a separate pinned checkout of `daniel-ballance/slop-guard` at `7c7963d6b0a7476f79369c5b6d3826ffcd48ec43`:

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

## 3. Run the Unapproved Differential Check (Expected to Block on First Adoption)

```bash
node "$SLOP_GUARD_TS" check . --base origin/main --protect-configs
```

With `--base`, policy, waivers, manifests, workspace membership, and inferred roots are read from the base commit, so adding `slop-guard.toml` and the workflow blocks with `protected-config-modified` and a first-adoption guidance message (along with any findings addressed by `init`'s new `source_roots` or `extra_allowed_tool_configs`, which take effect once approved in step 4). Fix any remaining blocking findings (`syntax-error`, `no-shadow-tool-config`, `conflicting-lockfiles`, `tracked-gitignored-file`, `shim-retirement-due`, `waiver-expired`, `missing-src-tree`); run `node "$SLOP_GUARD_TS" explain <rule>` for remediation details.

## 4. Request Owner Approval for the Protected Diff

**Never pass `--allow-config-changes` on your own authority.** Show the owner the full list of changed protected paths from step 3 (plus any generated `source_roots`, `extra_allowed_tool_configs`, and `extra_protected_paths`) and ask the owner to review and run (or explicitly approve running):

```bash
node "$SLOP_GUARD_TS" check . --base origin/main --protect-configs --allow-config-changes
```

Approval prints every differing protected path to stderr and applies the head `slop-guard.toml` to both base and head scans so existing debt is grandfathered while new violations fail.

## 5. Wire JUnit, Stryker Mutation, and Two-Job CI Gates

Static detection of test skips, early exits, and source reads is best-effort; JUnit and mutation gates are the backstops. Generate fresh reports outside the checkout and pass repeated `--junit` and `--min-tests` pairs (Vitest or `node:test`) plus `--stryker-report` and `--stryker-min-score` (once the adoption policy is merged to `origin/main`, or alongside owner approval):

```bash
node "$SLOP_GUARD_TS" check . --base origin/main --protect-configs \
  --junit "$REPORTS/unit.xml" --min-tests 1 \
  --stryker-report "$REPORTS/mutation.json" --stryker-min-score 0.80
```

* **Job 1 (Trusted Static):** Run `daniel-ballance/slop-guard/ts@7c7963d6b0a7476f79369c5b6d3826ffcd48ec43` with `pnpm/action-setup`, `base-ref` set to the PR base SHA, and `protect-configs: "true"`. Never load `uses: ./ts` from a PR checkout.
* **Job 2 (Project Execution):** Run `pnpm install --frozen-lockfile`, `tsc`, `oxlint --type-aware --deny-warnings`, `oxfmt --check`, `knip`, and tests emitting JUnit XML; layer in `domain_paths`, `layer_rules`, live verification, and Tier 3 Stryker mutation testing in follow-up PRs.
* Protect `slop-guard.toml`, `waivers.toml`, manifests, lockfiles, configs, `scripts/check.*`, `src/_shims/**`, and `.github/**` via `.github/CODEOWNERS`.
