---
name: slop-guard-adopt-ts
description: Progressively adopt slop-guard-ts in a greenfield or brownfield TypeScript (and optional React) repository with zero baseline-file churn.
---

# Adopting `slop-guard-ts`

Follow this staged workflow so the first PR stays green with zero legacy code rewrites.

## 1. Inspect the Repository First (Read-Only)

Run `doctor` from an isolated `slop-guard-ts` checkout or trusted action:

```bash
slop-guard-ts doctor .
```

Check:

* `workspaces` and `source_roots` (pnpm/npm workspaces vs. flat `src/`).
* `lockfile` (`pnpm-lock.yaml` or `package-lock.json` for semver shim retirement). If the package is a member of a parent pnpm workspace, `doctor` reports the ancestor `pnpm-lock.yaml`; run `slop-guard-ts check` from the workspace root (not the nested member directory) when validating lockfile-backed shim retirement.
* `unsupported` files (e.g., `.svelte`, `.vue`, `.astro`): record them explicitly rather than assuming full UI coverage.
* `react` status: `doctor` distinguishes `detected` (`package.json` depends on React) from `enabled` (`[ts].react` in `slop-guard.toml`). Verify where UI files live (e.g., `src/interfaces/ui` vs. `src/renderer`).

## 2. Dry-Run Initialization

```bash
slop-guard-ts init --dry-run --github .
```

Pass `--react` only if the repository ships React UI code. Verify `slop-guard.toml` uses `[ts]` and only configures role paths (`domain_paths`, `ui_paths`, `hooks_paths`, `bootstrap_paths`) that actually match real files (`empty-role-path` blocks vacuous paths). Replace the `REPLACE_WITH_TRUSTED_40_CHAR_COMMIT_SHA` placeholder in `.github/workflows/slop-guard-ts.yml` with the trusted `slop-guard` commit SHA before merging.

## 3. Prove the Differential Ratchet Against the Default Branch

Never rewrite legacy files on day one. Run against your base commit SHA:

```bash
BASE_SHA=$(git rev-parse origin/main)
slop-guard-ts check --base "${BASE_SHA}" --policy-ref "${BASE_SHA}" .
```

Existing violations are grandfathered and per-entity line ceilings can shrink but never grow. Blocking findings (`syntax-error`, `no-shadow-tool-config`, `no-embedded-git-repo`, `conflicting-lockfiles`, `tracked-gitignored-file`, `shim-retirement-due`, `waiver-expired`, `protected-config-modified`) always fail immediately.

## 4. Wire Two-Job CI Integrity

* **Job 1 (Trusted Static):** Run `ts/action.yml` pinned by an immutable 40-char commit SHA with `pnpm/action-setup@v4`, `--base`, `--policy-ref` resolved to the PR base SHA, and `--protect-configs`. Never load `uses: ./ts` from the PR checkout, and do not add `slop-guard-ts` to the guarded repo's `package.json`.
* **Job 2 (Project Execution):** Run `pnpm install --frozen-lockfile`, `tsc` (split server/UI/test tsconfigs verified independently with `--listFilesOnly`), `oxlint --type-aware --deny-warnings`, `oxfmt --check`, `knip`, and `vitest run --coverage --reporter=junit` gated with `slop-guard-ts check --junit`.
* Protect `slop-guard.toml`, `waivers.toml`, `package.json`, `pnpm-workspace.yaml`, `pnpm-lock.yaml`, `tsconfig*.json`, `.oxlintrc.json`, `vitest.config.*`, `vite.config.*`, `scripts/check.ts`, `src/_shims/**`, and `.github/**` via root `.github/CODEOWNERS` and branch protection.

## 5. Layer In Deeper Checks Over Follow-Up PRs

1. Isolate pure business logic under `domain_paths` and enforce `layer_rules`.
2. When React is enabled, add `ui_paths` + `hooks_paths` (`no-raw-use-effect`) and strict Vite React Compiler verification (`panicThreshold: "all_errors"`).
3. Add Tier 2 live verification (`scripts/verify-live.ts` + Playwright/CDP/axe + decoded OTLP scrubbing) and Tier 3 Stryker mutation testing (`slop-guard-ts check --stryker-report`).
