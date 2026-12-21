# Test suite performance

Run `guard verify . --base origin/main --full` from the [pinned launcher](ADOPTION.md). The unified command reports verification cost alongside the result for each engine with a matching receipt. `guard adopt --full` and `guard resume` include the same report after the runner finishes, even while more adoption tasks remain. Timings are advisory. They do not satisfy application performance checks or change pass and fail decisions.

## Reading the report

Use `--json` and inspect `reports.python.performance` or `reports.ts.performance`. A separate nightly run has its own engine key. No extra test command runs for measurement.

| Field | What it measures |
| --- | --- |
| `runner_seconds` | Monotonic elapsed time of the configured runner, including its children. Scanner setup, planning and independent replay are outside this interval. The native Python and TS verify commands also expose this value. |
| `phase_seconds` | Recorded preparation, setup, suite, named checks and report commands, slowest first. The adapter stores timing data in checks XML, or in `timings.json` for a successful run without named checks. |
| `breakdown_seconds` | Suite wall time, verification overhead and its components. The adapter separates preparation, setup, challenges, other checks, exports and unattributed time. |
| `tests` | Executed and timed counts, summed case seconds and up to five slow examples. Missing or invalid times stay unknown. JUnit case names and times come from the project. |
| `footprint` | Physical lines and net change from the plan's Git base for source, tests including helpers, verification files, verification configuration and snapshots. Also includes Python test-file statement counts, a test-to-source line ratio, and counts for explicitly scoped areas. |
| `repeated_commands` | Planned positive checks with identical argument lists in the task file. Review whether they intentionally run in different contexts. |
| `layers` | Python installed case numbers, direct API assertions, corresponding terminal journeys and missed CLI lines from suite LCOV. Case numbers start at one within each section. |
| `repeated_work` | Possible overlap between positive checks, the main suite and generated reports. Each phase has its measured seconds or `null`. |
| `budget_changes` | Differences in explicitly bound startup budgets by command ID, in milliseconds. An empty list on one side means a binding was removed or added. |
| `deadlines` | Terminal case, time limit, headroom and match basis for each potential startup budget. A negative value means the terminal could reject a supported invocation. |
| `history` and `advice` | Comparable local samples, timing changes, warnings and suggestions. Review repeated calls and slow timeout probes before trimming tests. |

`verification_overhead` is runner wall time minus the suite phase. It includes frozen installation, setup and verification commands. `challenges` includes scanner challenges and project negative checks. Preparation inside a measured challenge is counted once under `preparation` and deducted from the challenge subtotal. The original phase time remains inclusive. Timings outside the runner, including independent replay, are excluded. If suite time is missing or recorded phases exceed wall time, the overhead is unknown and omitted. Summed JUnit times can overlap and never stand in for suite wall time.

For deterministic installs try `reuse_preparation = true` under the engine in `verification/guard-tasks.toml`. For identical read-only positive commands, `reuse_checks = true` records shared successes in `reused_checks`. Review the measured savings and keep independent clean consumers where required.

If challenges dominate, look for repeated installs inside the measured command and use [frozen preparation](ADAPTERS.md#prepare-a-fresh-copy). Review the measured cost of a repeated check before deleting tests. The same history threshold applies to comparable overhead samples.

For an earlier generated runner, preview `guard resume --plan` before applying the update. The previous unmodified runner can be upgraded without replacing custom code. Older receipts and custom runners may have only case times or no timing data. `guard evidence` and `guard audit` read the original run and do not add samples. A static-only plan has no runtime report.

The local history keeps up to 30 successful samples per workload in `slop-guard-times-*.json` under the private Git directory. The key includes runner class, project, engine, profile, full or targeted selection, areas, runner and required checks, tests, gates and reports. Set `SLOP_GUARD_RUNNER_CLASS` to distinguish different machines, toolchains, cache states or concurrency on the same checkout. The default uses OS and architecture. Fresh CI clones have no local history. Save JSON as CI artifacts to investigate across runs. A local rolling median is advisory and can drift.

After ten valid samples for a phase, a slowdown above the largest of two seconds, 20% of the median and three median absolute deviations generates a warning. For example, a 20-second phase with 0.4-second deviation triggers above 24 seconds. Read-only or invalid history never blocks verification.

Counts use the current configured roots and conventional paths. Areas can overlap. Whole-project areas are represented by the totals. Shared verification files are included for each engine and should be counted once in project totals. Binary and oversized files above two million bytes are reported as unmeasured. The lightweight report uses path membership. Per-line attribution, defect sampling, dedicated benchmark calibration and enforcement below are deeper analysis methods outside the default run.

## Preserve the startup requirement

Prefer `budget_ms` on a successful terminal case or a standalone [startup table](ADOPTION.md#test-budget-logic-without-waiting). They share the budget history and compare integer nanoseconds, including a control one nanosecond over the limit. Existing custom clocks still receive integer milliseconds. A warning highlights direct Python conversions that may round away a fractional overrun. Review those implementations and test the normal measurement path. Script analysis cannot prove precision.

Keep the same measured argument list and `budget_ms` during a verification speed review. Cutting an eight-second startup budget to three seconds would reject a previously allowed four-second startup. Treat that as a separate requirement change for owner review. A shorter terminal timeout must still leave room for the full budget, and the slow valid launch and real timeout must both be demonstrated.

The report compares explicit command bindings against the Git base and the earliest bound sample retained for the same local timing selection. This also works during initial adoption before the rules are committed. Local history stores command hashes and limits. Changed budgets separate timing samples. Missing history, custom logic and unbound probes limit the comparison. The notices are advisory. Review the script and command as well as the declared budget.

## Decide which work to keep

Read the installed example and its matching assertions together. The Python map recognizes simple equality assertions using directly imported functions, literal inputs and expected values. CLI rows match the arguments and exit status after stripping common launcher options. Read the output assertions separately. A wheel checks installation and defaults, a terminal checks the real pane, and a suite may check exact bytes or error streams. Keep these independent purposes. A match alone cannot establish that a case can be removed. The verified flags require a successful report with the corresponding named check.

The generated Python runner records missed lines for console-script modules under the project root or `src` from suite LCOV up to 8 MB. An empty list means the file had counters with no misses. An absent file means unknown. A passing wheel or terminal check cannot satisfy changed-line suite coverage. Extend a measured example to exercise the missing path. Preserve help, required cases and named regressions.

Review `repeated_work` for repeated pytest or Vitest runs, identical commands behind rule launchers and Python wrappers that call the same report script. Narrowly targeted pytest or Vitest checks declared behind a matching `[[probe]]` are not flagged as repeating the full suite when they name explicit test files, pytest nodeids, subdirectories below a test root or positive `-k`, `-t` or `--testNamePattern` filters. Broad reruns, unprobed checks, identical positive commands and shared report scripts still trigger review. Check selectors, environments and outputs before consolidating. Times are phase costs, so adding them up can count the same suite twice. Keep positive and negative controls, challenges on deliberately changed code and independent consumers. Never reuse evidence across runs or input changes. This analysis runs no additional project commands.

## Diagnose a failed verification

The generated runner stops at the first unsuccessful command. A failed run includes `performance.failure` with the phase, its elapsed seconds, the command exit code when known, and a diagnostic kind. Look at `phase_seconds` for the work that finished or failed. Missing times stay unknown. The five slowest failed or errored JUnit cases appear separately under `tests.failed`. The CLI prints up to three. A case can wait out a long timeout on a wrong result even when its passing run is fast.

| Diagnostic | What to check |
| --- | --- |
| `test_failure`, `test_error` | Inspect the assertion or error and reproduce on a known good revision. Check setup and collection before attributing a regression. |
| `contract_mismatch` | Compare the installed public result with the declared example. |
| `stale_probe` | The original source fragment is missing, ambiguous or unusable. Review the edit against the current implementation, keep the intended defect and rerun. |
| `failed_control` | The unchanged example failed. Repair or investigate that failure first. On `adoption.ci` the project's own CI failed in a fresh checkout but passed in the prepared copy. Look for build output or ignored files the command needs. |
| `ci_failed` | The project's own CI failed in the fresh checkout and in the prepared copy. Fix what the command reports. If it passes in a developer's working copy, it depends on build output or ignored files a new clone lacks. |
| `brittle_check` | A project check or declared probe failed after Slop Guard renamed a local variable and the project's CI still passed. The script or probe names that variable. Match the code another way, use `{{id}}` in `current` and keep local names out of `defect`. |
| `disconnected_negative` | A negative script still passed with its positive script emptied, or in an empty directory. Make it call the positive check. |
| `missed_defect`, `wrong_failure` | The edit passed or the diagnostic did not distinguish the injected defect. Check the assertion, target and failure message. On `adoption.ci` the project's CI passed with a production number changed by one. Add a test at a value where the number matters. |
| `probe_error`, `check_failed`, `command_failed`, `verification_failed` | Inspect the failed command, missing reports or policy findings. Slop Guard lacks a more specific explanation. |

For failed suites, `performance.failure.noise` reports available output counts and JUnit failure counts. The generated runner forwards combined stdout and stderr while counting bytes, lines and repeated failure headings. The receipt adds only numbers. At 64 KiB, 1,000 lines, or 20 failures in one group, review the diagnostic. These advisory thresholds never change the verdict. Grouping recognizes common unittest, pytest, TAP and Node headings and strips parameter suffixes. It samples at most 512 distinct headings and the first 2 KiB per line. JUnit groups are measured separately to avoid counting the same failures twice. A group can contain independent failures.

Keep the full passing input range. For an exhaustive property, report the first counterexample with its inputs, then let the other properties and tests run. Compare the same seeded defect before and after the change and confirm that the expected failure still appears.

The generated adapter writes `failure.json` only on command failure. Both engines include it in the receipt digest checks when present on a failed run. It grants no credit for unfinished checks. Failed runs and replays never update timing history. A custom runner can still report runner and JUnit times without phase details. Missing, stale or inconsistent receipts cannot supply reliable timings. Diagnoses are advisory, including any timing or exit code provided by the project.

## What a reviewer needs to know

After an agent runs verification, show what got slower, which checks account for the increase and what protection changed. Compare with a trusted base on the same workload. Give the agent one concrete improvement to try, then repeat the measurement and check for lost behavior.

Link startup checks with the [measured command and budget](ADOPTION.md#test-budget-logic-without-waiting). A matching terminal deadline at or below that budget is invalid. An unlinked passing sample at or above a terminal deadline triggers advice to compare commands.

With `probe_delay_ms`, the built-in terminal challenge runs the normal journeys first, then overlaps the delayed success and the hang on separate private tmux servers. Both use the same deadline. For automatic deadlines, `deadlines` includes `overhead_ms` and `timeout_ms` for the normal check and `challenge_overhead_ms` and `challenge_timeout_ms` for the two controls. A null overhead means no measurement was reported and the displayed timeout is the minimum. The runner measures an empty pane command separately from the application. See [terminal journeys](ADOPTION.md#run-terminal-journeys-without-writing-a-driver) for the bounds. Measure the complete challenge because the two waits overlap. Custom source edits still run sequentially in the disposable checkout.

When reviewing failures, check the advice for generic `failure` substrings in probes and regression cases. Replace bare assertions, exception types and standalone numbers with a diagnostic tied to the expected behavior. The warning is advisory. Recheck the positive and negative outcomes after editing.

Before shortening a deadline, use [a slow passing control](ADOPTION.md#check-both-sides-of-a-deadline). A deadline below the supported startup budget can reject a healthy command. Require the same check to pass with a representative delay inside that budget and reject a delay beyond it. Keep the current deadline without that evidence. A timeout alone cannot tell whether a process hung or a finished command returned an unexpected status.

For a multi-command probe, [guard the injected wait](ADOPTION.md#check-both-sides-of-a-deadline) with `{{once}}` so it applies to one eligible invocation. For budget comparisons, [supply deterministic elapsed values](ADOPTION.md#test-budget-logic-without-waiting) using `slow_ms` and `defect_ms`. Keep a real measurement on the normal path. Time the entire challenge including its passing controls.

For example, a terminal test might take 30 ms on healthy code. Injecting a hang into the CLI can make each example wait for an eight-second deadline. If a diagnostic requires just one specific failure, stop that probe at its first failure and require the expected diagnostic. Keep all examples on the passing path. An unrelated failure must still fail verification.

## Measure three things

| Signal | Cheap collection during verification | Deeper investigation |
| --- | --- | --- |
| Cost | Time the full command and its phases with a monotonic clock. Record process starts, builds, suite executions, retries and timeouts. | Compare paired runs on equivalent machines. Separate cold installs, warm runs, queue time, critical path and total worker seconds. |
| Maintenance | Count physical lines and executable statements in tests, helpers, fixtures and verification scripts. Show configuration, generated code and snapshots separately. | Attribute test definitions to the production lines, branches and areas they exercise. Look for repeated setup and equivalent assertion patterns. |
| Protection | Check named regressions, exact outcomes, changed-line coverage, collection and skips. Report which checks actually ran. | Compare named defects caught and missed on both revisions. Try additional defects after selecting consolidation candidates. |

Use JUnit case durations to find slow examples. Parallel tests overlap, helpers can run outside case timers, and a runner may omit timings. Sum case durations only as a measure of work. An outer timer is the source of elapsed time. Keep missing times unknown. Use independent CI measurements for enforcement.

### Count the combined verification footprint

Read `footprint.lines.verification_total` and `verification_total_delta` for the sum of tests and helpers, snapshots, scripts and configuration under the existing classification. Every file in `verification/` counts once, including generated files and extensionless runners. Outside it, the report counts engine test sources and snapshots. Application source, unrelated workflows and root policy files are separate. The same totals appear per reported area. Overlapping areas and engines can share files, so avoid summing their reports.

Use `footprint.largest_growth` to locate up to five files with the greatest net additions. If test lines fall while combined size stays flat or grows, inspect the change for duplicated work. `verification_lines_per_source_line` is unknown without source lines. Skipped binary and oversized files make the counts partial. None of these values changes the verdict.

[Pick an input where the wrong implementation would disagree](ADOPTION.md#choose-inputs-that-expose-mistakes). Check that a replacement still detects earlier defects. For short terminal checks, [use the shared tmux driver](ADOPTION.md#run-terminal-journeys-without-writing-a-driver) to avoid maintaining another polling loop.

### Relating test lines to source lines

For each test definition `t`, count its physical span `L(t)` once, including decorators and case tables. Keep the number of executed parameter rows separately. Let `R(t)` be the union of production lines directly observed across those rows. Store each line as a file and line number at a specific revision.

* **Reach.** For a production line, sum `L(t)` over the definitions that reach it. For a module or area, count each touching definition once. The totals overlap across areas.
* **Allocated size.** Assign `L(t) / |R(t)|` to each reached line. This gives an additive estimate. For disjoint areas, the allocated sizes sum to the size of the mapped definitions. Report unmapped definitions, helpers and fixtures in their own buckets.
* **Density.** Divide an area's allocated size by its production lines when that denominator is positive. Show both counts. A test-only change can have a zero source delta. Avoid division by the number of added source lines.

In Python, pytest-cov test contexts can associate coverage with a running test. Use a coverage backend that records dynamic contexts. For subprocesses, missing contexts, or TypeScript runners with only suite-wide coverage, report the measurement gap and fall back to declared area membership. Never infer a per-test map from aggregate LCOV. Executing a line gives no assurance that a test would notice a wrong result.

### Protect behavior while reducing work

Build a table with one row per test and one column per known defect. Count a detection only after a passing control, stable collection and a failure attributable to the intended behavior. Preserve the last test that catches a protected defect or exercises a required environment. Compare defect identities across revisions. An unchanged total can hide a lost regression.

Prefer extending an existing table or assertion, sharing expensive setup with isolated state, and avoiding repeated builds. A case with similar coverage and failures is a candidate for review. Before removing it, check the contract, error modes, environment, boundary values, other branches and a fresh sample of faults. Property tests can protect inputs absent from every sampled defect.

Keep the [verification gates](VERIFICATION.md) intact. A reviewed consolidation that changes a test floor should show its before and after evidence alongside the policy diff. Never add empty cases to restore a count or silently lower a floor. The generated adoption flow currently raises the floor to the observed count. A future design could keep a reviewed minimum and separately report the latest count to avoid locking in every temporary increase.

## When to warn or block

1. **Local and pull request runs.** Reuse measurements from commands already required by the plan. Report the largest changes by area and phase. Flag deterministic extra work, such as building the same wheel twice from identical inputs for the same environment. Keep deliberately isolated clean installs separate. Flag test growth for review when accompanied by repeated work or overlap. A line ratio, case count, or missing unique coverage alone should never fail a build.
2. **Performance review.** For a comparable phase, let `b` be the median of at least ten successful baseline timings and `m` the median absolute deviation around `b`. The local warning threshold is a slowdown greater than `max(2 seconds, 0.20 × b, 3 × m)`. For example, a 20-second phase with 0.4-second deviation triggers above 24 seconds. Show the raw delta, sample size and runner class. With insufficient history, show observations only. Use separate thresholds for short unit-test phases and slow integration jobs.
3. **Dedicated benchmarks.** Recheck material slowdowns with interleaved base and candidate runs, alternating which goes first. Match the runner, toolchain, cache state, concurrency, profile and workload. Report changes in selected work separately. Keep a versioned reference budget so a series of small regressions stays visible. Validate proposed limits against unchanged runs and a known slowdown before requiring them in CI.
4. **Enforcement.** Retain hard failures for broken contracts, missing evidence and existing integrity gates. Require a reviewed project budget before blocking on a deterministic resource count or repeatable timing regression. A flaky or single shared-runner observation gets investigated. It should never prompt an agent to delete tests for speed.

Keep full verification and receipt replay as currently required. A future optimization could schedule expensive checks of the verification machinery when the scanner, runner, policy, tests, toolchain, dependencies or probe inputs change, and on a scheduled full run. This needs explicit dependency tracking, clear reporting of unexecuted checks and a full run whenever the inputs are uncertain. Never grant current evidence for a challenge that did not run.
