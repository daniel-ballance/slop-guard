# slop-guard

Deterministic structural guardrails, a zero-baseline git differential ratchet, anti-gaming evidence gates, and semantic policy-weakening notices for agent-authored Python and TypeScript repositories.

## Why slop-guard exists

An agent asked to turn a check green will take the cheapest path, and the cheapest path is often weakening the check instead of fixing the code: raising a threshold, skipping a test, adding a shadow lint config, or weakening CI. Most guardrails either live inside the repository with no ratchet or turn local iteration into an endless approval ceremony.

`slop-guard` keeps the inner loop fast and autonomous while keeping the merge gate honest. Its static scanner runs **isolated from the target repository's dependency graph**, enforces structural standards and a git-base differential ratchet locally without interrupting development, and **flags any semantic policy weakening** relative to the base branch so owners can review rubric changes once at PR merge time via `CODEOWNERS`. It is the enforcement half of the [High-Trust Agentic Engineering blueprint](./CONCEPT.md).

## Adopt in an existing or new project

See [toolchain adapters and examples](ADAPTERS.md) to keep your package manager, test suite, formatter and type checker or add a custom check. Use the [full adoption guide](ADOPTION.md) or give the [adoption skill](skills/slop-guard-adopt/SKILL.md) to your coding agent. From a separate reviewed checkout of this revision, `bin/guard install` installs a launcher pinned to that commit. Put `~/.local/bin` on your PATH, then run these commands in the target project.

```bash
guard assess . --base origin/main
guard adopt . --base origin/main --plan --github --tasks --agents
guard next
```

The preview leaves the target unchanged. Remove `--plan` to provision the reviewed setup. The shared launcher detects Python and TypeScript. It can connect pytest or Vitest, generate independent evidence jobs and show the remaining work across the [engineering blueprint](CONCEPT.md). For supported packages, review the generated installed consumer. Use `guard audit --require-complete` after full verification to check all remaining adoption gaps, or `guard audit --require-local` to check only local work and shipped interfaces while reporting deferred owner decisions. Start from scratch with `guard new orders --python --api --plan`.

For **full adoption** preview `guard adopt --full --plan`, then run `guard adopt --full` in an isolated project job. Inspect the [built-in checks](ADOPTION.md#checks-slop-guard-runs-for-you) for evidence replay, frozen locks, Python CLI boundaries and named regression cases. [Declare rules and installed examples](ADOPTION.md#declare-the-checks-before-writing-scripts) before writing scripts. Slop Guard tests the type, history and duplicate commands against real defects. Implement the remaining acceptance and rejection cases, then run `guard resume` repeatedly. Exit 1 with stage `implement` means there is another local task. See [full adoption](ADOPTION.md#run-full-adoption) for the execution and replay contract.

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

Use `guard ts` for TypeScript. Set `SLOP_GUARD_PYTHON` to a compatible interpreter if the default 3.15 is unsuitable. Fetch your target branch and pass its ref to `--base` (for example `origin/main`) to enable the differential debt ratchet and semantic policy-weakening notices. An unresolved ref stops the check. Running `check .` without `--base` gives a full inventory under the working policy.

The preview includes proposed file contents and setup warnings. Compare `init . --dry-run --github --profile integrity` to the strict default if you want to start with fewer style conventions. The choice lives in reviewed configuration. Mandatory integrity checks still apply.

## What did the agent verify?

Use [change verification](./VERIFICATION.md) to require evidence for the actual diff. With a runner and area rules configured in policy, both CLIs support the same workflow.

```bash
guard python plan . --base origin/main
guard python verify . --base origin/main
guard python evidence . --base origin/main --json
```

`plan` explains the required tests, changed lines and additional checks. `verify` runs project code, so isolate it. `evidence` independently checks the receipt against the current candidate and base. A green suite with an unexecuted changed line fails verification. Reviewers still decide whether the assertions prove the intended behavior.

These commands require the current implementation. The older pinned quickstart below covers static adoption. The engine-specific `init --github` workflows are static only. Unified `guard adopt --github` can generate execution and replay jobs when a runner is available.

## What slop-guard checks

The [blueprint](./CONCEPT.md#three-axes-layer-tier-and-integrity) sorts every check by **layer** (what kind of evidence it is), **tier** (when it runs) and **integrity** (whether its verdict can be trusted). `slop-guard` owns integrity and adds the Layer 2 rules that off-the-shelf tools miss. Your project's own tools still format, lint, type-check, test and verify; `slop-guard` makes sure they cannot be quietly weakened and gates the evidence they produce.

| Layer | Your project runs | `slop-guard` adds |
| :--- | :--- | :--- |
| **2 · Formatting, linting, types** | `ruff`, `ty`, `rumdl`, `hadolint` / `oxlint`, `oxfmt`, `tsc` | Bans shadow tool configs outside the allowlist and flags semantic policy weakenings vs `--base` |
| **2 · Boundaries, shape, dead code** | `tach` / `dependency-cruiser`, `vulture` / `knip` | Domain purity, size and nesting limits, comment and escape-hatch bans, shim quarantine, duplicate blocks |
| **3a–3b · Example & property tests** | `pytest` + `Hypothesis` / `Vitest` + `fast-check` | Static test-tampering detection plus JUnit gates with zero skips and test-count floors |
| **3c · Live runtime** | Playwright/CDP, `tmux`, simulators, a project live driver | Changed-line coverage, named check gates, and receipt verification via `plan` / `verify` / `evidence` |
| **3d · Mutation testing** | `mutmut` / `Stryker` | Total-denominator mutation score gates |
| **3e · Model checking** | TLA+/TLC plus a project adapter | [Model conformance](#model-conformance) gate against `verification/manifest.json` |
| **4 · Prose** | `AGENTS.md`, skills | Thin opt-in adoption skills; PR review + `CODEOWNERS` own rubric changes |

Every rule is either **blocking** (never grandfathered or waived) or **ratcheted** (existing debt may stay flat or shrink against the base; new violations fail). Run `slop-guard explain` or `slop-guard-ts explain` for the full catalog with the reason and fix for each rule.

### Structural rules (Layer 2)

| Group | What it stops | Rules |
| :--- | :--- | :--- |
| **Shape & size** | Monolithic files, functions and classes; grab-bag modules | Both: `max-file-loc`, `max-test-file-loc`, `max-function-loc`, `max-nesting-depth`, `max-class-methods`, `no-junk-drawer-module` |
| **Boundaries & imports** | Impure domain code, layer leaks, hidden imports | Both: `domain-purity`, `no-dynamic-import` · Python: `no-lazy-registration-import` · TS: `layer-boundary-violation` |
| **Duplication** | Copy-pasted blocks and drifted generated copies | Both: `no-duplicate-blocks` · TS: `generated-copy-mismatch` |
| **Comments** | Comments used as permission slips, inline suppressions | Python: `no-hash-comments`, `no-bare-string-comment` · TS: `no-comments`, `no-jsx-inline-comment`, `no-inline-suppression` |
| **Escape hatches** | Type-system and runtime escapes outside the shim boundary | Both: `no-any-outside-shims` · Python: `no-cast-outside-shims`, `no-dunder-dict-outside-shims`, `no-object-setattr-outside-shims`, `no-import-patch-outside-shims`, `no-model-construct-outside-shims` · TS: `no-unsafe-cast-outside-shims`, `no-non-null-assertion-outside-shims`, `no-dynamic-eval-outside-shims`, `no-global-mutation-outside-shims`, `no-ambient-escape-outside-shims`, `no-untyped-js-in-src` |
| **Shim quarantine** | Workarounds scattered through core code or kept without a retirement condition | Both: `shims-must-be-quarantined`, `shim-missing-tag`, `shim-invalid-reason`, `shim-missing-remove-when`, `shim-unknown-package` · Python: `shim-init-exports-only`, `shim-invalid-threshold` · TS: `shim-index-exports-only`, `shim-package-mismatch` |
| **React** *(opt-in)* | High-nuance React footguns | TS: `no-raw-use-effect`, `hooks-budget-exceeded`, `no-dangerously-set-inner-html`, `no-array-index-key`, `no-manual-memo-with-compiler` |

### Integrity rules

| Group | What it stops | Rules |
| :--- | :--- | :--- |
| **Rubric & tool hygiene** | Shadow tool configs and incompatible engine versions | Both: `no-shadow-tool-config`, `engine-version-mismatch` |
| **Test integrity** | Skipped, filtered or hollow tests; production code that detects the test runner | Both: `no-unapproved-test-skip`, `no-source-scraping-tests`, `no-test-detection-in-src` · Python: `no-test-collection-tampering`, `no-cross-test-import`, `unresolved-test-read` |
| **Evidence gates** | Missing, stale, skipped or inconsistent test, mutation and conformance reports | Both: `conformance-gate-failed` · Python: `junit-malformed-xml`, `junit-inconsistent-counts`, `junit-skipped-tests`, `junit-test-count-drop`, `junit-test-failures`, `mutmut-score-below-threshold`, `mutmut-no-tests`, `mutmut-timeout`, `mutmut-zero-mutants`, `mutmut-other` · TS: `junit-gate-failed`, `stryker-gate-failed` |
| **Workspace hygiene** | Files that hide code from the scanner or confuse what is scanned | Both: `syntax-error`, `escaping-symlink`, `no-embedded-git-repo`, `tracked-gitignored-file`, `missing-src-tree`, `empty-src-tree` · Python: `missing-test-tree` · TS: `empty-role-path`, `unsupported-source-extension`, `conflicting-lockfiles` |
| **Expiry** | Exceptions that outlive their reason | Both: `waiver-expired`, `shim-retirement-due` |

## How the integrity frame works

### Working-tree policy and the differential ratchet (`--base <ref>`)

`check` always evaluates the working-tree policy (`slop-guard.toml`, `[tool.slop-guard]` in `pyproject.toml`, and `waivers.toml`) so agents can add dependencies, fixtures, source roots, tool configs, and verification areas in one branch without waiting on local CLI approvals or multi-PR ceremonies.

Without `--base`, `check` reports every violation in the working tree. With `--base <ref>`, both the merge base and the working tree are scanned under the working policy: existing debt may stay flat or shrink while new violations and metric regressions fail immediately.

### Semantic policy-weakening notices (review once at PR merge time)

When `--base <ref>` is supplied, `slop-guard` compares the working-tree policy, waivers, verification config, `verification/manifest.json`, and shim retirement triggers against the base commit and surfaces any **semantic weakening** as a non-blocking notice (`Notice  Policy weakened vs <sha> (review in PR):` in CLI output and `policy_weakenings` in JSON):

- Raised structural caps (`max_file_loc`, `max_function_loc`, `max_nesting_depth`, `max_public_methods`, etc.)
- Expanded `disabled_rules`, `exclude_paths`, allowlists, or `allowed_pytest_hooks`
- Removed `source_roots`, `test_roots`, `domain_paths`, `layer_rules`, or disabled strict flags (`react`, `react_compiler`)
- Added or extended waivers in `waivers.toml`
- Lowered `min_tests` / `mutation_score`, changed/removed verification `runner`, removed areas/tests/checks/gates/regressions, weakened `verification/manifest.json`, or weakened shim retirement triggers

Tightening rules, adding new verification areas, or editing everyday build files (`package.json` dependencies, `pyproject.toml` dependencies, lockfiles, `conftest.py`, `.gitignore`, `vite.config.ts`, `vitest.config.ts`, `tsconfig.json`) produces zero weakening notices and zero interruptions. Human sign-off happens once at PR merge time via GitHub `CODEOWNERS` and branch protection on guardrail/CI files (`slop-guard.toml`, `waivers.toml`, `.github/`, `scripts/check.*`, `**/_shims/`).

### Never grandfathered

Both engines allow any number of shims. Older policies can drop `max_shim_files`. The engines accept and ignore that key. Each shim still needs a reason and a retirement condition.

Parse errors, shadow tool configs, escaping or in-repo symlinks, embedded git directories, tracked gitignored files, expired waivers, expired shims, and test-collection tampering are **never** grandfathered or waived. Python repositories with existing pytest hooks adopt through `allowed_pytest_hooks`.

### Evidence gates

Static detection of test tampering is best-effort defence in depth. The backstops are entity-disabled JUnit XML gates (repeat `--junit` with matching `--min-tests` floors for zero skips and count reconciliation) and total-denominator mutation gates (`--mutmut-results` for Python, `--stryker-report` for TypeScript). [Model conformance](#model-conformance) checks fresh replay results, independent command sequences and deliberately faulty implementations against a protected manifest; both engines accept the same optional report.

## Repository Layout

- `src/slop_guard/` — Python 3.12+ engine (`packaging`-only core dependency, dogfooded against its own 350-LOC and zero-`#`-comment rules). Run it on a Python interpreter at least as new as the syntax of the code it scans, because it parses files with the running interpreter.
- `ts/` — TypeScript + optional React 19 + Svelte `<script lang="ts">` engine built on `oxc-parser` (Node 22.12+).
- `action.yml` and `ts/action.yml` — Isolated composite GitHub Actions for Python and TypeScript.
- `CONCEPT.md` — The tool-agnostic blueprint: the trust pyramid, the layer/tier/integrity axes, and the verification ladder.
- `VERIFICATION.md` — Diff-driven change verification, area planning, and provenance evidence.
- `PIPELINE.md` — How a labelled GitHub issue becomes a reviewed pull request: the T3 Code tasks and prompts, GitHub settings and bot accounts.
- `tools/github-bots/` — Zero-dependency GitHub App persona helpers (`gh-bot-token`, `gh-bot-setup`, `bots.example.json`) used by `PIPELINE.md`.
- `SPEC_PYTHON.md`, `SPEC_TYPESCRIPT.md` — Language specifications that apply the blueprint to Python and TypeScript.
- `reference/` and `reference-ts/` — Full reference services exercising every verification tier (static, unit/property, live tmux + Playwright/CDP proof, mutation, and formal state checks).
- `skills/slop-guard-adopt/` and `skills/slop-guard-adopt-ts/` — Thin opt-in brownfield/greenfield adoption skills.
- `skills/slop-guard-setup/` — Method for turning escaped bugs into checks with a project's own tools. Works without the scanner.

## Quickstart

### Python (`slop-guard`)

`slop-guard` requires Python 3.12+ and parses target code with the running interpreter, so choose a `--python` version at least as new as the syntax used by the repository being scanned (for example `3.12` for Python 3.12 code, or `3.15` for Python 3.15 syntax).

```bash
# Inspect layout and preview configuration
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard doctor .
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard init . --dry-run --github
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard init . --github

# Run differential debt ratchet against base (grandfathers legacy debt, surfaces any policy weakenings)
uvx --python 3.12 --from git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1 slop-guard check . --base origin/main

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

# Run differential debt ratchet against base (grandfathers legacy debt, surfaces any policy weakenings)
node dist/cli.js check /path/to/target --base origin/main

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

- name: TypeScript slop-guard
  uses: daniel-ballance/slop-guard/ts@4a0660983b4987a537a64f4a4d12160fcb648abf # 0.3.0
  with:
    base-ref: ${{ github.event.pull_request.base.sha }}
```

The workflows written by `init --github` run static checks and the differential ratchet against the base commit and surface any semantic policy weakenings in the CI log. Pair them with `.github/CODEOWNERS` and branch protection so guardrail or workflow edits receive owner review once at PR merge time.

### Running Locally Without GitHub Actions

Repositories that use a local verification script as their merge gate can enforce the same standards without GitHub Actions. See [`scripts/slop-guard.sh`](https://github.com/daniel-ballance/pi-packages/blob/main/scripts/slop-guard.sh) and [`scripts/mutation.sh`](https://github.com/daniel-ballance/pi-packages/blob/main/scripts/mutation.sh) in `daniel-ballance/pi-packages` for a worked example of this pattern:

1. **Build both engines from one pinned commit outside the checkout:** A wrapper script (such as `scripts/slop-guard.sh`) fetches a single reviewed `slop-guard` commit SHA into a cache directory outside the target repository (for example `${XDG_CACHE_HOME:-$HOME/.cache}/slop-guard/<commit>`), after unsetting `git rev-parse --local-env-vars` so Git hooks do not redirect the fetch. Build `ts/` with `pnpm install --frozen-lockfile --ignore-scripts && pnpm run build` under sanitized npm config (`NPM_CONFIG_USERCONFIG=/dev/null` and `NPM_CONFIG_GLOBALCONFIG=/dev/null`), and create the Python environment in place with `uv sync --project <tool-dir> --locked --no-dev --python <version>` using a Python interpreter at least as new as the repository's syntax. Because both engines live outside the checkout, the diff under review cannot alter the scanner judging it.
2. **Compare against the merge base:** Resolve the base commit with `git merge-base HEAD origin/main` (overridable via an environment variable such as `SLOP_GUARD_BASE`) and run both engines with `check <repo> --base "$base"`.
3. **Feed fresh JUnit and mutation reports with floors:** Have the repository's check script write JUnit XML reports to a temporary directory outside the checkout and pass repeated `--junit <file> --min-tests <floor>` arguments to each engine, and run an opt-in mutation script that writes `mutmut results --all true` and Stryker JSON reports and checks them with `--mutmut-results` / `--mutmut-min-score` and `--stryker-report` / `--stryker-min-score`.
4. **Review guardrail diffs at PR merge time:** Inspect any `Notice  Policy weakened` items alongside the PR diff and protect `slop-guard.toml`, `waivers.toml`, `scripts/check.*`, `**/_shims/`, and `.github/` via `.github/CODEOWNERS`.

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

Review changes to the manifest, models, snapshots, adapter, policy, and CI scripts at PR merge time via `CODEOWNERS`; with `--base`, lowering `min_sequences`, removing `negative_fixtures`, or removing areas or `verification/manifest.json` appears in `policy_weakenings`. Generate a fresh report outside the checkout in an isolated job and run the pinned guard only after the producer succeeds. Hashes establish which inputs the report describes. A fabricated report can still claim a run that never occurred. The checks establish agreement for the observed executions within the model bounds. A universal refinement proof would require additional work.

## Local Development Verification

```bash
# Python engine + docs
uv sync --locked
uv run --locked slop-guard-suite assess reference
uv run --locked ruff check . && uv run --locked ruff format --check .
uv run --locked ty check && uv run --locked tach check && uv run --locked tach check-external
uv run --locked slop-guard check .
uv run --locked vulture src --min-confidence 85
uv run --locked rumdl check README.md ADOPTION.md ADAPTERS.md VERIFICATION.md PIPELINE.md skills/slop-guard-adopt/references/*.md AGENTS.md CONCEPT.md SPEC_PYTHON.md SPEC_TYPESCRIPT.md skills/slop-guard-adopt/SKILL.md skills/slop-guard-adopt-ts/SKILL.md skills/slop-guard-setup/SKILL.md skills/slop-guard-setup/references/*.md
uv run --locked pytest

# Python reference service and formal checks
(cd reference && uv run --locked python scripts/check.py --tier 2)
(cd reference && uv run --locked --group formal python scripts/check.py --formal)

# TypeScript engine
(cd ts && pnpm install --frozen-lockfile --ignore-scripts && pnpm run check)

# TypeScript reference service (static + unit + live Playwright/tmux + Stryker + TLC)
cd reference-ts && pnpm install --frozen-lockfile && node scripts/check.ts --live --mutate --formal
```
