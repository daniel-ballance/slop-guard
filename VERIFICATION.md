# Verify a change

Start with an observable requirement. For an order filter, create an open order and a cancelled order, request cancelled orders, and assert the exact returned IDs. Also check no matches and the original unfiltered request. A high suite-wide coverage number can coexist with zero executions of the new filter.

## Daily use

Use a reviewed build of Slop Guard outside the target repository. Fetch the base and its history. Run these commands from the target after the project has adopted a verification policy.

```bash
slop-guard plan . --base origin/main
slop-guard verify . --base origin/main
slop-guard evidence . --base origin/main --json
```

The TypeScript CLI accepts the same arguments. Replace `slop-guard` with `node "$GUARD_DIR/ts/dist/cli.js"`. Use the same project, base, `--full`, and `--profile` setting for all three commands.

1. **Plan** runs static checks and shows the changed files, selected areas, reasons, line ranges, required reports, and any semantic policy weakenings vs `--base`. It also identifies inactive areas. Planning runs no project commands. A successful plan still needs verification.
2. **Verify** executes the configured runner in the target project. It collects fresh reports, checks for mid-run edits, evaluates the evidence, and saves a receipt. Runner output goes to stderr. Use a disposable, low-privilege environment for untrusted projects.
3. **Evidence** recomputes the plan and static checks and re-evaluates the saved reports without executing the project. Rerun verification after a change, a different merge candidate, or a new CI attempt.

By default, receipts live under Git's private directory, scoped to the engine and project. To move a receipt between jobs, pass `--receipt <file>` to both `verify` and `evidence`. Use an existing parent directory outside the worktree. Relative paths resolve from the checked project. Treat reports as potentially sensitive build artifacts.

Use `--json` for an agent. Read `ok`, `violations`, `policy_weakenings`, `missing`, `plan` and, after execution, `observed`. A command error includes `error`, `error_code` and a recovery `hint`. The schema version is 1. Exit 0 means the requested step passed, 1 means findings or incomplete verification, and 2 means an invocation, configuration or operational error.

## Adopt a policy

Start with a runner that already works in the project. For example, a Python project using pytest and pytest-cov can put the following in `pyproject.toml`. Replace the package, test name and floor with real values. For `slop-guard.toml`, use `python-verification` and `python-verification.areas`.

```toml
[tool.slop-guard-verification]
runner = [
  "uv", "run", "--locked", "pytest", "--cov=orders",
  "--cov-report=lcov:{evidence}/coverage.info", "--junitxml={evidence}/junit.xml",
]
min_tests = 20

[[tool.slop-guard-verification.areas]]
id = "baseline"
paths = ["src"]

[[tool.slop-guard-verification.areas]]
id = "orders"
paths = ["src/orders", "tests/orders"]
tests = ["test_list_only_cancelled_orders"]
```

Keep one baseline area over every source root. All matching areas contribute, so narrower areas still add their own requirements. Without it, a new directory needs a matching area entry in the same branch so verification knows what to run. `init` writes a baseline area, and `doctor` reports any source root that no area fully covers.

Keep the verification table alongside the existing static policy in `slop-guard.toml` (or `pyproject.toml`). The separate tables (`[python-verification]` / `[ts-verification]`) allow older static scanners to parse the file. Current scanners also accept a nested `verification` table inside the selected static policy. Defining both forms is an error.

A TypeScript service with a project runner can use the following policy in `slop-guard.toml`.

```toml
[ts-verification]
runner = ["node", "scripts/check.ts", "--planned"]
min_tests = 10
mutation_score = 0.85

[ts-verification.profiles.ios]
runner = ["node", "scripts/check-ios.ts", "--planned"]

[[ts-verification.areas]]
id = "api"
paths = ["src/interfaces/api"]
tests = ["Orders > lists only cancelled orders"]
checks = ["http-crud-and-validation"]
needs = ["storage"]

[[ts-verification.areas]]
id = "ui"
paths = ["src/interfaces/ui"]
checks = ["browser-desktop-and-mobile-axe"]
scenarios = [
  "Open composer on a narrow viewport and confirm primary actions remain reachable",
]
profile_checks = { ios = ["ios-sim-keyboard"] }

[[ts-verification.areas]]
id = "storage"
paths = ["src/db", "migrations"]
checks = ["concurrent-cas-and-restart"]
gates = ["conformance"]
```

See the working [Python policy](./reference/pyproject.toml) and [runner](./reference/scripts/check.py), and the [TypeScript policy](./reference-ts/slop-guard.toml) and [runner](./reference-ts/scripts/check.ts). The two engine policies in [pyproject.toml](./pyproject.toml) and [ts/slop-guard.toml](./ts/slop-guard.toml) invoke test tools directly.

### How the plan is selected

- The working tree supplies the verification policy so adding a new feature directory, area, runner, test, check, or profile works in a single branch with no two-PR tax. The merge base supplies the change comparison, and any semantic weakening of verification policy relative to `--base` (lowered `min_tests` or `mutation_score`, changed or removed `runner`, removed areas, tests, checks, gates, regressions, or `profile_checks`) is surfaced under `policy_weakenings` for PR review.
- The plan includes tracked edits, additions, deletions, both sides of renames and visible untracked files. Paths are relative to the project. Each prefix selects the named file or directory and descendants. Use `.` for the whole project. Globs are unsupported.
- Give each area a unique `id`. All matching areas contribute requirements. A `needs` list adds other areas recursively. Include downstream consumers, schemas, migrations and shared libraries explicitly. Dependencies come from the policy.
- Code changes require JUnit. Added or modified production lines under source roots also require LCOV. Deletions still select tests. Once areas exist, unmapped production code and UI/runtime assets under source roots (`.css`, `.scss`, `.less`, `.tcss`, `.html`, `.htm`, `.sql`) block verification until mapped to an area in policy; assets do not require LCOV counters. `verify` skips the runner while unmapped files block the plan. Pass `--collect-incomplete` to collect reports anyway. After the runner finishes, `verify` rechecks the policy and the plan, and fails if the candidate changed during the run.
- Unmatched documentation edits get static checks only. Map documentation to a runner and named checks to require link or example tests. `--full` selects every area and requires JUnit on default runs even on a clean tree. For a project with production sources, default full verification also requires LCOV. When there are no changed production lines, verification and replay use a positive counter on a nonempty production line as a sample. This exercises the changed-line checks without modifying the project or repeating the suite. The plan keeps `lines` empty and the sample appears in `observed.coverage`. Once lines change, coverage must satisfy all actual changed ranges. Profile runs retain their own requirements.
- Areas can declare descriptive `scenarios = ["..."]`. `plan` surfaces matched scenarios (including transitive `needs`) without prescribing which browser, terminal, simulator, or manual workflow an environment uses, and without requiring extra report files on its own.
- Areas can declare capability-scoped `profile_checks = { <profile> = ["..."] }` with an optional `[<engine>-verification.profiles.<profile>]` `runner` override. Default runs enforce only portable `checks` and disclose matched profiles in `available_profiles`. Passing `--profile <name>` to `plan`, `verify`, and `evidence` enforces only that profile's matched checks via `checks.xml` under its own receipt, skipping runner execution when no matched area declares checks for that profile. Never fake or silently skip missing hardware in default `checks`.
- `min_tests` defaults to 1. `mutation_score` defaults to 0.8 and must be greater than zero and at most 1. Protect guardrail policy, verification manifests, and CI workflows via `.github/CODEOWNERS` at PR merge time.

### Runner contract

Slop Guard executes the `runner` argument array without a shell from the checked project. It provides a fresh directory as `SLOP_GUARD_EVIDENCE` and substitutes its path for `{evidence}` in arguments. `SLOP_GUARD_PLAN` contains the JSON plan. Return zero only when the selected checks succeed. Write the UTF-8 files listed in `plan.reports` directly in that directory.

| Report | Required evidence |
| --- | --- |
| `junit.xml` | A passing suite meeting the floor with no skipped cases. Each required `tests` name must appear exactly once. Use the reporter's exact case names, including parameter IDs. |
| `checks.xml` | JUnit cases for named `checks` such as live browser flows, database restarts or build checks. Emit a case only after the corresponding assertion ran. |
| `coverage.info` | LCOV with project-relative `SF` paths and `DA` execution counts. TypeScript also accepts `lcov.info`. Enable `branches` to require `BRDA` data and reject missed decisions on changed lines. |
| `mutation.txt` or `stryker.json` | The existing mutmut results or Stryker report for the `mutation` gate. |
| `conformance.json` | The project's model replay report for the `conformance` gate, checked against `verification/manifest.json`. Any reduction to `min_sequences`, removed `negative_fixtures`, or removed areas vs `--base` is surfaced in `policy_weakenings` for PR review. |
| `regressions.json` | Expected assertion failures on the merge base for named regression examples. |

Changed files with no measured changed lines fail. A reported zero count fails, as do missing counters on common executable statements identified by the parser. For a multiline statement, the counter may be on the enclosing statement or initializer. The coverage summary lists those locations in `statement_lines`. Keep coverage paths portable between jobs and instrument every in-scope production file. Some instrumentation omits type-only lines, comments or multiline expressions. Inspect the reported ranges when a change cannot be measured. Branch data is required per affected file when enabled. Source analysis and counters cannot establish complete path coverage or the quality of an assertion.

### Require a distinguishing example

An area can declare `regressions = { "Orders > filters by status" = "expected one cancelled order" }`. This also requires exactly one passing candidate case of that name. The project runner must run the same test on the merge-base implementation in an isolated environment and record the observed failure, using the actual merge-base SHA from the plan.

```json
{
  "base_sha": "<merge-base SHA>",
  "failures": {
    "Orders > filters by status": {
      "kind": "assertion",
      "message": "expected one cancelled order, got two"
    }
  }
}
```

An unrelated failure, build error or missing case leaves verification incomplete. Slop Guard validates the runner's report. The project owns the test setup and base execution. Agree on independent acceptance examples before implementation and inspect whether they capture the user's intent.

## Enforce the result in CI

1. Pin a reviewed scanner with support for the policy schema. Roll out scanner support before enabling new policy keys when a repository pins its own older scanner. Review the runner and area definitions, then merge them into the trusted base. A missing runner blocks changes that need reports.
2. Run `verify --full` in an isolated execution job with no secrets or write permissions. Upload the receipt for each engine and project, even on failure. Keep the individual job results.
3. In a separate clean checkout of the same candidate with full history, run the base scanner's `evidence --full` against each receipt. Require every static and execution job to succeed. The receipt binds the plan, project, base, policy revision, candidate HEAD, changed contents and modes, report digests, process exit and GitHub run and attempt where available.
4. Protect the workflow and require the final job in the repository's merge rules. Rerun all producers on a new attempt. A failed or cancelled producer must block the merge.

This repository's [workflow](./.github/workflows/ci.yml) uses **Reconcile change evidence with the reviewed base**. During the initial transition from a base without the verifier it requires the existing static and execution jobs and announces that receipt replay is unavailable. Generated `init --github` workflows provide static checks. Add project execution and replay jobs separately or use [guard adopt --github](ADOPTION.md) with a configured runner.

Receipts are unsigned. Their hashes detect stale or inconsistent reports. A process able to fabricate reports and recompute hashes can still misrepresent execution. Use trusted collectors, protected scripts, independent tests and review for high-impact changes. A test-count floor protects quantity. It cannot detect every removed or replaced test.

On command failure, the generated adapter can emit an optional `failure.json` diagnostic. It cannot substitute for required evidence or change the verdict. See [Test suite performance](TEST_PERFORMANCE.md) for the unified launcher’s timing and test size report, the local warning threshold and techniques to check that a smaller suite still detects known defects.

## Triage a blocked change

Fix author findings first. In JSON, `fails_check` identifies a failing finding, `grandfatherable` says whether the ratchet can carry an existing violation, and `policy_weakenings` lists any semantic policy relaxations relative to `--base` for PR review. For metric growth, compare `previous`, `target`, `ceiling` and `delta`. Map any unmapped production files to an area in policy before re-running `verify`.
