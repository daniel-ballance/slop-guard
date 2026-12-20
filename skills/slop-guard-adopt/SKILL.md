---
name: slop-guard-adopt
description: Adopt slop-guard in an existing or new Python repository using isolated execution, a git-base differential ratchet, and PR-boundary CODEOWNERS review.
---

# Adopt `slop-guard`

Use this skill to onboard a Python repository (3.12+, greenfield or brownfield) onto `slop-guard` without rewriting legacy code or adding `slop-guard` to the repository's `pyproject.toml` or `uv.lock`.

Choose a `--python` interpreter at least as new as the syntax used by the repository (minimum `3.12`; use e.g. `3.15` for Python 3.15 syntax), because `slop-guard` parses files with the running interpreter.

## Procedure

1. **Inspect before editing** (isolated execution from a pinned commit):

   ```bash
   SPEC="git+https://github.com/daniel-ballance/slop-guard@8772c6d4ec6c654a7471944244cf9d927808fcd1"
   uvx --python 3.12 --from "$SPEC" slop-guard doctor .
   uvx --python 3.12 --from "$SPEC" slop-guard init . --dry-run --github
   ```

   Review discovered `source_roots`, `test_roots`, nested `projects`, and warnings.

2. **Initialize idempotently:**

   ```bash
   uvx --python 3.12 --from "$SPEC" slop-guard init . --github
   ```

   * Writes `[python]` to `slop-guard.toml` (creating it or preserving a sibling `[ts]` table, keeping guardrail policy separate from `pyproject.toml`), plus `.github/workflows/slop-guard.yml` and `.github/CODEOWNERS` (or prints a snippet for an existing `CODEOWNERS` / `docs/CODEOWNERS`).
   * When pytest collection hooks already exist, `init` writes their exact names (plus defaults) into `allowed_pytest_hooks` and prints a review notice.
   * Review `source_roots`, `test_roots`, `allowed_tool_configs`, `allowed_pytest_hooks`, and optional roles (`domain_paths`, `shim_paths`, `bootstrap_paths`). Do not weaken caps or add a baseline file for legacy debt—`--base` ratcheting grandfathers existing debt 1-to-1.

3. **Run the differential check:**

   ```bash
   uvx --python 3.12 --from "$SPEC" slop-guard check . --base origin/main
   ```

   * With `--base`, both the merge base and working tree are scanned under the new working-tree policy so legacy debt is grandfathered immediately while new violations fail.
   * Resolve any blocking findings (`no-shadow-tool-config`, `syntax-error`, `shim-retirement-due`, `no-test-collection-tampering`). Run `uvx --python 3.12 --from "$SPEC" slop-guard explain <rule>` for remediation guidance.
   * Any semantic weakening of an existing policy relative to `--base` appears as a non-blocking `Notice  Policy weakened` section for PR review; owner sign-off happens once at PR merge time via `.github/CODEOWNERS`.

4. **Add JUnit and mutation gates:**

   Static detection of test-collection tampering is best-effort; JUnit and mutation gates are the backstops. Generate fresh reports outside the checkout and pass one `--junit` and `--min-tests` per suite plus `--mutmut-results` (from `mutmut results --all true`) and `--mutmut-min-score`:

   ```bash
   uvx --python 3.12 --from "$SPEC" slop-guard check . --base origin/main \
     --junit "$REPORTS/unit.xml" --min-tests 1 \
     --mutmut-results "$REPORTS/mutmut.txt" --mutmut-min-score 0.80
   ```

5. **Roll out deeper layers in follow-up PRs:** start with policy, workflow, `CODEOWNERS`, and JUnit gating; add `domain_paths` / `tach.toml`, `mutmut` domain mutation floors, and live verification in subsequent PRs.

6. **Opt in to model conformance for a critical state machine.** Use a reviewed guard revision supporting `--conformance-report`. Protect `verification/` and CI scripts via `.github/CODEOWNERS`. Follow the [report contract](../../README.md#version-1-report-contract) and [Python reference](../../SPEC_PYTHON.md#order-conformance). Replay model steps through the service, explore independent traces and require specific negative fixtures to fail. Generate a fresh report outside the checkout and add `--conformance-report "$REPORTS/conformance.json"` to the differential check. Regenerate the model graph in formal CI and review changes to bounds and evidence in PRs.

## Change verification after static adoption

Use a reviewed scanner revision that supports `plan`, `verify` and `evidence`. Compare the strict and `--profile integrity` dry runs before selecting conventions. Review the exact proposed contents, root coverage, and warnings with the owner in the PR.

Follow the [verification contract](../../VERIFICATION.md) for project-specific runners, named acceptance cases, coverage, and CI isolation. Run `plan . --base origin/main` before execution, run `verify` in an isolated project job, and run `evidence` with the same base and settings in a clean independent job. Report missing evidence and any untested behavior.
