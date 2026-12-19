# slop-guard

Guardrail integrity for agent-authored Python and TypeScript repositories: protected policy with owner approval, a zero-baseline git differential ratchet, anti-gaming evidence gates, and the structural rules ordinary linters miss.

## Why slop-guard exists

An agent asked to turn a check green will take the cheapest path, and the cheapest path is often weakening the check instead of fixing the code: raising a threshold, skipping a test, adding a shadow lint config, or editing the CI script. Most guardrails live inside the repository the agent edits, so they are only as strong as the agent's restraint.

`slop-guard` closes that gap. Its static scanner runs **isolated from the target repository's dependency graph and from unapproved PR-head policy**, so a change cannot quietly weaken the rubric it is judged by. It is the enforcement half of the [High-Trust Agentic Engineering blueprint](./CONCEPT.md): *never let an agent grade its own homework*.

## Try it without writing files

Use a separate reviewed Slop Guard checkout with the revision you want to run. The [Bash launcher](./bin/guard) exports the selected commit's engine into your user cache and builds TypeScript on first use. Keep the same pin as CI. From the target repository, with uv for Python or Node.js and pnpm for TypeScript, run the following.

```bash
GUARD_DIR=/path/to/reviewed/slop-guard
export SLOP_GUARD_PIN="$(git -C "$GUARD_DIR" rev-parse HEAD)"
export PATH="$GUARD_DIR/bin:$PATH"

guard python doctor .
guard python check . --base origin/main
guard python init . --dry-run --github
```

Use `guard ts` for TypeScript. Set `SLOP_GUARD_PYTHON` to a compatible interpreter if the default 3.15 is unsuitable. The launcher requires an explicit base for `check` and enables protected checks. Fetch your actual target branch and use its ref in place of `origin/main`. An unresolved ref stops the check. Direct `slop-guard check .` without a base gives a full inventory under the working policy.

The preview includes proposed file contents and setup warnings. Compare `init . --dry-run --github --profile integrity` to the strict default if you want to start with fewer style conventions. The choice lives in reviewed configuration. Mandatory integrity checks still apply.

## What did the agent verify?

Use [change verification](./VERIFICATION.md) to require evidence for the actual diff. With a runner and area rules in the reviewed base, both CLIs support the same workflow.

```bash
guard python plan . --base origin/main
guard python verify . --base origin/main
guard python evidence . --base origin/main --json
```

`plan` explains the required tests, changed lines and additional checks. `verify` runs project code, so isolate it. `evidence` independently checks the receipt against the current candidate and base. A green suite with an unexecuted changed line fails verification. Reviewers still decide whether the assertions prove the intended behavior.

These commands require the current implementation. The older pinned quickstart below covers static adoption. Generated workflows need separate project execution and evidence jobs for this assurance.

## What slop-guard checks

The [blueprint](./CONCEPT.md#three-axes-layer-tier-and-integrity) sorts every check by **layer** (what kind of evidence it is), **tier** (when it runs) and **integrity** (whether its verdict can be trusted). `slop-guard` owns integrity and adds the Layer 2 rules that off-the-shelf tools miss. Your project's own tools still format, lint, type-check, test and verify; `slop-guard` makes sure they cannot be quietly weakened and gates the evidence they produce.

| Layer | Your project runs | `slop-guard` adds |
| :--- | :--- | :--- |
| **2 · Formatting, linting, types** | `ruff`, `ty`, `rumdl`, `hadolint` / `oxlint`, `oxfmt`, `tsc` | Bans tool configs outside the trusted allowlist and protects the ones that exist |
| **2 · Boundaries, shape, dead code** | `tach` / `dependency-cruiser`, `vulture` / `knip` | Domain purity, size and nesting limits, comment and escape-hatch bans, shim quarantine, duplicate blocks |
| **3a–3b · Example & property tests** | `pytest` + `Hypothesis` / `Vitest` + `fast-check` | Static test-tampering detection plus JUnit gates with zero skips and test-count floors |
| **3c · Live runtime** | Playwright/CDP, `tmux`, simulators, a project live driver | Protects the verification harness and gate scripts |
| **3d · Mutation testing** | `mutmut` / `Stryker` | Total-denominator mutation score gates |
| **3e · Model checking** | TLA+/TLC plus a project adapter | [Model conformance](#model-conformance) gate against a protected manifest |
| **4 · Prose** | `AGENTS.md`, skills | Thin opt-in adoption skills; agents never record approvals |

Every rule is either **blocking** (never grandfathered or waived) or **ratcheted** (existing debt may stay flat or shrink against the base; new violations fail). Run `slop-guard explain` or `slop-guard-ts explain` for the full catalog with the reason and fix for each rule.

### Structural rules (Layer 2)

| Group | What it stops | Rules |
| :--- | :--- | :--- |
| **Shape & size** | Monolithic files, functions and classes; grab-bag modules | Both: `max-file-loc`, `max-test-file-loc`, `max-function-loc`, `max-nesting-depth`, `max-class-methods`, `no-junk-drawer-module` |
| **Boundaries & imports** | Impure domain code, layer leaks, hidden imports | Both: `domain-purity`, `no-dynamic-import` · Python: `no-lazy-registration-import` · TS: `layer-boundary-violation` |
| **Duplication** | Copy-pasted blocks and drifted generated copies | Both: `no-duplicate-blocks` · TS: `generated-copy-mismatch` |
| **Comments** | Comments used as permission slips, inline suppressions | Python: `no-hash-comments`, `no-bare-string-comment` · TS: `no-comments`, `no-jsx-inline-comment`, `no-inline-suppression` |
| **Escape hatches** | Type-system and runtime escapes outside the shim boundary | Both: `no-any-outside-shims` · Python: `no-cast-outside-shims`, `no-dunder-dict-outside-shims`, `no-object-setattr-outside-shims`, `no-import-patch-outside-shims`, `no-model-construct-outside-shims` · TS: `no-unsafe-cast-outside-shims`, `no-non-null-assertion-outside-shims`, `no-dynamic-eval-outside-shims`, `no-global-mutation-outside-shims`, `no-ambient-escape-outside-shims`, `no-untyped-js-in-src` |
| **Shim quarantine** | Workarounds scattered through core code or kept without a retirement condition | Both: `shims-must-be-quarantined`, `shim-missing-tag`, `shim-invalid-reason`, `shim-missing-remove-when`, `shim-unknown-package`, `shim-budget-exceeded` · Python: `shim-init-exports-only`, `shim-invalid-threshold` · TS: `shim-index-exports-only`, `shim-package-mismatch` |
| **React** *(opt-in)* | High-nuance React footguns | TS: `no-raw-use-effect`, `hooks-budget-exceeded`, `no-dangerously-set-inner-html`, `no-array-index-key`, `no-manual-memo-with-compiler` |

### Integrity rules

| Group | What it stops | Rules |
| :--- | :--- | :--- |
| **Rubric protection** | Unapproved edits to policy, lockfiles, tool configs, CI and gate scripts | Both: `protected-config-modified`, `no-shadow-tool-config`, `engine-version-mismatch` |
| **Test integrity** | Skipped, filtered or hollow tests; production code that detects the test runner | Both: `no-unapproved-test-skip`, `no-source-scraping-tests`, `no-test-detection-in-src` · Python: `no-test-collection-tampering`, `no-cross-test-import`, `unresolved-test-read` |
| **Evidence gates** | Missing, stale, skipped or inconsistent test, mutation and conformance reports | Both: `conformance-gate-failed` · Python: `junit-malformed-xml`, `junit-inconsistent-counts`, `junit-skipped-tests`, `junit-test-count-drop`, `junit-test-failures`, `mutmut-score-below-threshold`, `mutmut-no-tests`, `mutmut-timeout`, `mutmut-zero-mutants`, `mutmut-other` · TS: `junit-gate-failed`, `stryker-gate-failed` |
| **Workspace hygiene** | Files that hide code from the scanner or confuse what is scanned | Both: `syntax-error`, `escaping-symlink`, `no-embedded-git-repo`, `tracked-gitignored-file`, `missing-src-tree`, `empty-src-tree` · Python: `missing-test-tree` · TS: `empty-role-path`, `unsupported-source-extension`, `conflicting-lockfiles` |
| **Expiry** | Exceptions that outlive their reason | Both: `waiver-expired`, `shim-retirement-due` |

## How the integrity frame works

### Plain vs. base-anchored checks (`--base <ref>`)

Without `--base`, `check` scans the working tree under its local policy. With `--base <ref>`, policy (`slop-guard.toml`, `pyproject.toml`, `waivers.toml`), waivers, manifests, and inferred source/test root discovery are read from that commit unless an owner has approved the change (below). Structural debt is compared against the merge base under that single policy, so legacy debt may stay flat or shrink while new violations and metric regressions fail immediately.

### Protected policy and configs (`--protect-configs`)

With `--base`, any addition, edit, or deletion of policy or waiver files blocks until an owner approves it. Adding `--protect-configs` extends protection to lockfiles, tool configurations, `conftest.py`, ignore files, and declared protected paths (including `scripts/check.sh`, `scripts/check.py`, and `.github` by default).

### Owner approval (`slop-guard approve`) and first adoption

An owner approves protected changes by running `slop-guard approve --base <ref>` at a terminal. It lists every protected path whose Git content or file mode differs from the base, and every inferred source or test root that is added, removed or changes kind, asks for a typed confirmation, and writes `slop-guard.approval`, a small file committed with the change and tied to exactly those entries. Each engine keeps its own table in that file, so a repository checked by both engines needs both `slop-guard approve` and `slop-guard-ts approve`.

`check` reads the record. With a matching record the protected changes stop blocking (every other rule still applies), the approved paths are printed to stderr and `config_changes_allowed`, and head policy applies to both scans so existing debt is grandfathered under the new policy. A further change to the Git content or mode of a protected file, or to the inferred roots, makes the record stop matching, and the change blocks again until it is re-approved; other edits do not. A record left over from an earlier change is ignored while nothing protected changes, and is reported as approving a different set of changes once something does. First adoption uses the same flow.

The record makes approval visible and bound to what was reviewed. `approve` insists on a terminal and a typed reply, but it cannot tell who is typing and nothing stops someone who deliberately forges the file, so agent instructions must say agents never run `approve` or edit the record.

### Never grandfathered

Parse errors, shadow tool configs, escaping or in-repo symlinks, embedded git directories, tracked gitignored files, expired waivers, expired shims, and test-collection tampering are **never** grandfathered or waived. Python repositories with existing pytest hooks adopt through `allowed_pytest_hooks`.

### Evidence gates

Static detection of test tampering is best-effort defence in depth. The backstops are entity-disabled JUnit XML gates (repeat `--junit` with matching `--min-tests` floors for zero skips and count reconciliation) and total-denominator mutation gates (`--mutmut-results` for Python, `--stryker-report` for TypeScript). [Model conformance](#model-conformance) checks fresh replay results, independent command sequences and deliberately faulty implementations against a protected manifest; both engines accept the same optional report.

## Repository Layout

- `src/slop_guard/` — Python 3.12+ engine (`packaging`-only core dependency, dogfooded against its own 350-LOC and zero-`#`-comment rules). Run it on a Python interpreter at least as new as the syntax of the code it scans, because it parses files with the running interpreter.
- `ts/` — TypeScript + optional React 19 + Svelte `<script lang="ts">` engine built on `oxc-parser` (Node 22.12+).
- `action.yml` and `ts/action.yml` — Isolated composite GitHub Actions for Python and TypeScript.
- `CONCEPT.md` — The tool-agnostic blueprint: the trust pyramid, the layer/tier/integrity axes, and the verification ladder.
- `SPEC_PYTHON.md`, `SPEC_TYPESCRIPT.md` — Language specifications that apply the blueprint to Python and TypeScript.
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

A single root `slop-guard.toml` can configure both `[python]` and `[ts]` in mixed monorepos.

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

## Model conformance

For a state machine with a formal model, the project owns the adapter between model actions and real operations. Replay each reachable transition through the service and database, then generate commands independently and check the observed steps against the model. Run the same checks against deliberately defective implementations to show that the harness detects known faults.

Both engines accept one `--conformance-report <file>` per check. Paths are absolute or relative to the checked project. The corresponding input in both GitHub Actions is `conformance-report`. Use a reviewed engine revision containing this flag. Existing release pins above predate it.

```bash
# From this checkout, with the TypeScript engine built
reports=$(mktemp -d)
(cd reference && uv run --locked python -m verification.conformance --report "$reports/python.json")
uv run --locked slop-guard check reference --conformance-report "$reports/python.json"
(cd reference-ts && node scripts/conformance/main.ts --report "$reports/ts.json")
node ts/dist/cli.js check reference-ts --conformance-report "$reports/ts.json"
```

The reference runners use checked-in TLC graphs for routine replay. Their `--formal` modes also regenerate the graphs with SHA-256-pinned TLC and require an exact match. See the [Python model and adapter](./SPEC_PYTHON.md#order-conformance) and [TypeScript retry model](./SPEC_TYPESCRIPT.md#order-conformance) for scope and refresh commands.

### Version 1 report contract

The protected [Python manifest](./reference/verification/manifest.json) and [TypeScript manifest](./reference-ts/verification/manifest.json) show working policies. Both documents use UTF-8 JSON with unique object keys, integer numbers, `version` set to `1` and a nonempty `areas` array. Match areas by unique `name`. The report also needs `manifest_sha256` over the exact bytes of `verification/manifest.json`. All hashes are lowercase SHA-256 hex.

| Manifest area | Required report evidence for that area |
| --- | --- |
| `name` and `covered_sha256` | Same name and nonempty map of relative file paths to hashes. The guard rehashes every file and rejects symlinks and traversal. Include the model, configuration, graph, adapter, runner and relevant production code. |
| `conformance.transitions_sha256` | `expected` lists all transition IDs. Hash the ASCII-sorted IDs with a newline after each, including the last. `exercised` must contain exactly the same IDs. |
| `conformance.min_sequences` | A positive floor for the number of distinct command traces in `sequences`. |
| `conformance.negative_fixtures` | `detected` lists exactly the required faulty implementations caught by the checks. |
| Every area | `counterexamples` must be an empty array. |

IDs use ASCII letters, digits and `_ . : , -` without spaces. Each ID array must be nonempty and free of duplicates. The report accepts only the fields above. A failure blocks the check even when using the differential ratchet. `--json` exposes counts under `gates.conformance`.

Protect the manifest, models, snapshots, adapter, policy and CI scripts through owner review and `--base <ref> --protect-configs`. With `--base`, the manifest must match the base commit unless the owner approved that specific path. Generate a fresh report outside the checkout in an isolated job and run the pinned guard only after the producer succeeds. Hashes establish which inputs the report describes. A fabricated report can still claim a run that never occurred. The checks establish agreement for the observed executions within the model bounds. A universal refinement proof would require additional work.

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

# Python reference service and formal checks
(cd reference && uv run --locked python scripts/check.py --tier 2)
(cd reference && uv run --locked --group formal python scripts/check.py --formal)

# TypeScript engine
(cd ts && pnpm install --frozen-lockfile --ignore-scripts && pnpm run check)

# TypeScript reference service (static + unit + live Playwright/tmux + Stryker + TLC)
cd reference-ts && pnpm install --frozen-lockfile && node scripts/check.ts --live --mutate --formal
```
