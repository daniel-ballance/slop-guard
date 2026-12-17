---
name: slop-guard-adopt
description: Adopt slop-guard in an existing or new Python repository in minutes using isolated tool execution and a git-base differential ratchet.
---

# Adopt `slop-guard`

Use this skill when onboarding a Python repository (3.12–3.15, greenfield or brownfield) onto `slop-guard` without rewriting legacy code or polluting the app's dependency graph.

## Procedure

1. **Inspect before editing** (isolated tool execution — never add `slop-guard` to the app's runtime dependencies):

   ```bash
   uvx --python <repo-python> slop-guard doctor
   uvx --python <repo-python> slop-guard init --dry-run --github
   ```

2. **Initialize idempotently:**
   * Run `uvx --python <repo-python> slop-guard init --github` (preserves existing `pyproject.toml`, `ruff`, `pytest`, and workflows).
   * Inspect `[tool.slop-guard]` in `pyproject.toml`: confirm `source_roots`, `test_roots`, and add optional roles (`domain_paths`, `shim_paths`, `bootstrap_paths`) **only** for boundaries that genuinely exist in the repo.
   * For brownfield repos with legacy debt, **do not** weaken caps or create a baseline JSON file—use `--base origin/main` differential ratcheting so existing debt is grandfathered while new/growing slop fails immediately.

3. **Verify zero-regression baseline pass:**

   ```bash
   uvx --python <repo-python> slop-guard check --base origin/main --policy-ref origin/main
   ```

   * If any blocking rule triggers (`no-shadow-tool-config`, `syntax-error`, `shim-retirement-due`), run `uvx slop-guard explain <rule>` and resolve the root cause directly.

4. **Progressive layer rollout (do not boil the ocean on day 1):**
   * **PR 1 (today):** `[tool.slop-guard]`, thin CI caller workflow, and `CODEOWNERS` on rubric/workflow paths.
   * **PR 2:** Add `tach.toml` (`root_module = "forbid"`) mapping the repo's real package boundaries.
   * **PR 3:** Add `verification/feature_map.yaml` and live end-to-end verification flows for the repo's real user journeys.
