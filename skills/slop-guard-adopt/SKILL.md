---
name: slop-guard-adopt
description: Adopt slop-guard in an existing or new Python repository using isolated execution, a git-base differential ratchet, and owner-approved policy changes.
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

   * Writes `[python]` to `slop-guard.toml` (preserving a sibling `[ts]` table) or `[tool.slop-guard]` to root `pyproject.toml`, plus `.github/workflows/slop-guard.yml` and `.github/CODEOWNERS` (or prints a snippet for an existing `CODEOWNERS` / `docs/CODEOWNERS`).
   * When pytest collection hooks already exist, `init` writes their exact names (plus defaults) into `allowed_pytest_hooks` and prints a review notice.
   * Review `source_roots`, `test_roots`, `allowed_tool_configs`, `allowed_pytest_hooks`, and optional roles (`domain_paths`, `shim_paths`, `bootstrap_paths`). Do not weaken caps or add a baseline file for legacy debt—`--base` ratcheting grandfathers existing debt 1-to-1.

3. **Run the unapproved differential check (expected to block on first adoption):**

   ```bash
   uvx --python 3.12 --from "$SPEC" slop-guard check . --base origin/main --protect-configs
   ```

   * With `--base`, policy, waivers, manifests, and inferred roots are read from the base commit, so adding a new policy file when the base lacks one blocks with `protected-config-modified` and a first-adoption guidance message, while adding workflow files under `--protect-configs` blocks with `protected-config-modified` and ordinary protected-path guidance.
   * Resolve any other blocking findings not addressed by the generated policy (`no-shadow-tool-config`, `syntax-error`, `shim-retirement-due`, `no-test-collection-tampering`); entries written by `init` (such as `allowed_pytest_hooks` or `allowed_tool_configs`) take effect only once approved in step 4. Run `uvx --python 3.12 --from "$SPEC" slop-guard explain <rule>` for remediation guidance.

4. **Request owner approval for the protected diff:**

   **Never run `slop-guard approve` yourself and never create or edit `slop-guard.approval`.** Show the owner the full list of blocked protected paths from step 3 (plus any `allowed_pytest_hooks` and `allowed_tool_configs` entries) and ask the owner to review them, run:

   ```bash
   uvx --python 3.12 --from "$SPEC" slop-guard approve . --base origin/main
   ```

   at an interactive terminal, and commit `slop-guard.approval`.

   `slop-guard.approval` is a visible, content-bound seatbelt that ties owner review to the exact protected changes (it is not a lock against deliberate forgery). Once the owner has written and committed `slop-guard.approval`, re-run the same check from step 3:

   ```bash
   uvx --python 3.12 --from "$SPEC" slop-guard check . --base origin/main --protect-configs
   ```

   `check` reads `slop-guard.approval`, prints every approved protected row to stderr (and any newly inferred source roots when both policies infer sources), and evaluates both base and head under the new policy so legacy debt is grandfathered while new violations fail. Any change that alters a protected entry (including mode changes) or changes an inferred root or its kinds (`source`/`test`)—such as adding an unprotected file that creates a new inferred root or adds a kind to an existing root—causes the record to stop matching until the approved content is restored or the owner re-runs `approve` (other blocking checks still apply).

5. **Add JUnit and mutation gates:**

   Static detection of test-collection tampering is best-effort; JUnit and mutation gates are the backstops. Generate fresh reports outside the checkout and pass one `--junit` and `--min-tests` per suite plus `--mutmut-results` (from `mutmut results --all true`) and `--mutmut-min-score` (once the adoption policy is merged to `origin/main`, or alongside owner approval):

   ```bash
   uvx --python 3.12 --from "$SPEC" slop-guard check . --base origin/main --protect-configs \
     --junit "$REPORTS/unit.xml" --min-tests 1 \
     --mutmut-results "$REPORTS/mutmut.txt" --mutmut-min-score 0.80
   ```

6. **Roll out deeper layers in follow-up PRs:** start with policy, workflow, `CODEOWNERS`, and JUnit gating; add `domain_paths` / `tach.toml`, `mutmut` domain mutation floors, and live verification in subsequent PRs.

7. **Opt in to model conformance for a critical state machine.** Use a reviewed guard revision supporting `--conformance-report`. List the manifest, model, graph, adapter files and runner in `protected_paths`, preserving existing defaults. Name individual Python files so bytecode caches stay outside the approval record. Follow the [report contract](../../README.md#version-1-report-contract) and [Python reference](../../SPEC_PYTHON.md#order-conformance). Replay model steps through the service, explore independent traces and require specific negative fixtures to fail. Generate a fresh report outside the checkout and add `--conformance-report "$REPORTS/conformance.json"` to the base-anchored check. Regenerate the model graph in formal CI and require owner review of changes to bounds and evidence.

## Change verification after static adoption

Use a reviewed scanner revision that supports `plan`, `verify` and `evidence`. Older pins may only support static adoption. Compare the strict and `--profile integrity` dry runs before selecting conventions. Review the exact proposed contents, root coverage and warnings with the owner. Resolve invalid proposals and upstream drift before requesting approvals.

Follow the [verification contract](../../VERIFICATION.md) for project-specific runners, named acceptance cases, coverage and CI isolation. Once the base contains the policy, run `plan . --base origin/main` before execution. Run `verify` in an isolated project job and `evidence` with the same base and settings in a clean independent job. Report missing evidence and any untested behavior. Keep owner approvals separate from verification.
