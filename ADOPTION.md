# Adopt Slop Guard

Start with a working repository and keep shipping while you improve it. The [blueprint](CONCEPT.md) explains the engineering practices. The [capability catalogue](src/slop_guard/adoption/blueprint.toml) turns each into a task with prerequisites, an acceptance check, a deliberate failure case and an owner decision.

## One instruction for a coding agent

Use the [adoption skill](skills/slop-guard-adopt/SKILL.md) from a reviewed checkout. Copy the entire skill directory, including its references, if your agent requires installation. A useful starting request is below.

> Adopt Slop Guard fully. Preserve working conventions, establish the differential ratchet first, and work through the applicable capabilities in reviewable changes. Verify each improvement with a real passing case and a known failure. Show me the remaining product decisions and any claims you could not verify.

The CLI can inventory, plan, provision policy and CI, run the configured suites and reconcile evidence. The agent implements project-specific work such as extracting a domain boundary, identifying a pricing invariant or exercising checkout in a real browser. Owners decide the intended behaviour, formal claims, review settings and production permissions. Installing a tool grants no deployment authority.

## Install once

The scanner uses Bash, Git and uv. Add Node and pnpm for the TypeScript scanner, including on npm projects. Keep a separate reviewed checkout of this repository. From its root run the following.

```bash
bin/guard install
export PATH="$HOME/.local/bin:$PATH"
```

This writes a small launcher pointing to that checkout and pins the engine sources to the current commit. Keep the checkout available. Choose another destination with `bin/guard install /absolute/path/to/guard`. Existing files are preserved. You can also export `SLOP_GUARD_PIN` and use `bin/guard` directly. Local changes outside the pin are excluded. Only generate CI with a commit available in the upstream Slop Guard repository.

The launcher caches the pinned engines outside the project and builds TypeScript on first use. Set `SLOP_GUARD_PYTHON` if the scanner needs another Python interpreter, at least 3.12 and new enough to parse your code. Both explicit `guard python` and `guard ts` commands remain available.

## Run full adoption

Use a disposable environment with no production credentials. The two execution commands below run project code in place. The preview is read-only.

```bash
guard adopt . --full --base origin/main --plan
guard adopt . --full --base origin/main --json
guard resume . --base origin/main --json
```

After verification, review [test suite performance](TEST_PERFORMANCE.md) under `reports.<engine>.performance`. On failure, inspect `failure.kind` and `tests.failed`. A stale probe needs a reviewed source edit before it can test behavior. On `adoption.ci`, `ci_failed` means the project's own CI fails in a fresh checkout and in the prepared copy, `failed_control` means it fails only in the fresh checkout, and `missed_defect` means it passed with a changed constant. Check the slowest phases and cases, test growth since the base, and repeated commands. Prefer extending an existing example or table for the next behavior. Verify a specific failure before and after consolidation. Keep named regressions and test floors intact.

The first execution provisions policy, project instructions and the portable runner. It connects the project’s [existing checks](#keep-your-toolchain), checks the selected lock and sets up installed consumers on compatible projects. Install locked dependencies with the project’s own package manager first. Keep custom runner contracts and wire missing checks manually. Preview with `guard resume --plan` at any time.

For a custom manager, declare [frozen preparation](ADAPTERS.md#prepare-a-fresh-copy) once. Check the first edit during onboarding. Full verification requires LCOV for production code even on a setup-only diff. The scanner samples an executed line using the existing suite report. After a real source change it checks the changed lines. For a separate coverage export, see the [runner contract](skills/slop-guard-adopt/references/runner.md).

For each shipped interface, inspect `adoption.interfaces`. A passing test of an installed artifact needs a required named check that covers its manifest. Resume can add the missing manifest path in a separate area for a matching task on the generated runner. With a custom runner, follow the reported area, manifest and check name. Credit requires a matching case in replayed evidence.

Each execution checks the candidate, runs full verification and independently replays evidence in a fresh local Git checkout including uncommitted source files. For generated runners it raises the test floor to the observed count and repeats verification and replay after that change. It never lowers a floor. A local replay cannot establish separate hosted trust or effective branch protection.

Follow `stage`, `milestones`, `next` and `resume`. Execution returns 1 while local work remains. At `implement`, read the acceptance and rejection cases, use a [declarative check](#declare-the-checks-before-writing-scripts) or implement a meaningful check pair and run the returned command again. Several pairs can be implemented together. Start with user-visible examples and invariants. At `check`, `verify`, `replay` or `interfaces`, repair the reported problem and resume. Exit 2 means invalid input or an environment problem. Exit 0 at `external` means `adoption.local_complete` is true and only deferred items remain; report them to their owners. Full completion requires `stage` `complete` with `adoption.complete` true. Preview exits 0 on success without establishing completion.

When a capability needs custom scripts, put the two scripts at the paths in `next.files`, for example `verification/adoption/examples.py` and `verification/adoption/examples.negative.py`. Python uses `uv run --locked python -I` or `poetry run python -I` and TypeScript uses Node with `.ts` files. Isolated mode keeps `types.py` from shadowing the standard library and ignores `PYTHONOPTIMIZE` so assertions run. Use installed imports or explicitly add a separate helper directory such as `verification/lib` to the end of `sys.path`. Existing task commands are preserved. If upgrading from plain Python commands, add `-I` before each script path in `verification/guard-tasks.toml` and review helper imports.

Both commands must exit successfully. The first must assert a real outcome. The second must show that a specific defect is rejected for the right reason. Use disposable fixtures. Never accept a missing tool, unrelated crash or empty check as evidence.

A negative script must exercise its positive check. Import the positive script's check function, or run the positive command against the defective fixture. Under `-I` load a sibling script with `runpy.run_path` or a subprocess. When the project has script pairs, resume binds `challenge.scripts`. In a disposable prepared copy Slop Guard first runs every positive and negative script as they are. Each must pass there, with only the dependency install and the task `prepare` steps. A script that reads build output, caches or ignored files from your working copy stops verification with `failed_control`. Build what it needs inside the script or in `prepare`. Slop Guard then empties the positive script and each helper it names, and runs the negative script. It must now fail. A negative that compares its own constants or repeats the logic still passes and verification stops with `disconnected_negative`. When the positive check is a plain command with no script, the negative script must at least fail in an empty directory without the project. A script pair earns credit only while `challenge.scripts` stays required and passes with the scanner's own command. Removing that binding reopens every paired task and every probe that names a local variable. Prefer a declared check and probe, where the scanner injects the defect into the real command. On resume the CLI binds both commands to required checks for subsequent changes. Inspect the preview and review their assertions and scope at merge. For custom runners use the names in `next.checks` and the [runner contract](skills/slop-guard-adopt/references/runner.md).

Every invocation rebuilds progress from current policy, files and fresh evidence. There is no approval file or writable completion list. Preserve the same base, optional scope and receipt arguments across sessions. If a step fails, repair it without deleting requirements. Complete unblocked tasks before handing off external decisions.

### Keep your toolchain

See the [adapter guide](ADAPTERS.md) for working examples and a custom formatter probe. Choose the tools you want for each job. A Python project can keep Black for formatting, Ruff for linting and mypy for types. A TypeScript project can keep one Biome check or separate Prettier and ESLint commands. When a root Biome config explicitly sets `formatter.enabled` to `false`, new setups use Biome for linting and leave formatting to another tool. Slop Guard suggests defaults for gaps and leaves your dependencies, scripts and tool settings alone.

Use `guard adopt --full --plan` to review the exact commands and config paths. A new policy can include recognized, tracked root files such as `biome.jsonc`, `.prettierrc`, `ruff.toml` and `mypy.ini`. Check the rules and exclusions inside them. Existing policies keep their own allowlists. Nested Biome configs and untracked overrides still require review.

Full adoption with a compatible runner chooses checks separately for each language.

1. Keep existing task bindings and project checks. For an explicit choice use a quoted key such as `"adoption.format" = ["pnpm", "exec", "biome", "ci", "src", "tests"]` in `[ts.checks]` in `verification/guard-tasks.toml`. Use `"adoption.types"` for types and `"lint.team"` for a separate linter.
2. Reuse simple read-only package commands or Python GitHub Actions steps with recognized flags and literal paths. For example, `biome check src tests` runs through `pnpm exec`. Discovery never runs package scripts. Review complex wrappers and glob patterns manually.
3. Use project configuration and declared dependencies to infer checks. If several choices remain, select one in the task file and run `guard resume --plan`. Check the proposed scope before executing. Keep other package managers and suites through the [runner contract](#connect-existing-verification).

Python projects using uv or Poetry can keep Black, Ruff, Flake8, isort, ty, mypy, Pyright and Tach. TypeScript projects using pnpm or npm can keep Biome, Prettier, ESLint, Oxfmt, Oxlint and tsc. Use a custom check for other tools. Automatic setup requires a [compatible locked suite](ADAPTERS.md#choose-a-starting-point). Review npm test hooks and any Poetry extras before execution.

### Checks Slop Guard runs for you

Inspect `adoption.local_controls` after replay. Each entry records the specific behaviour that passed. These checks discharge the mechanical part of the corresponding local task. Review the remaining scope with the project owner. Keep additional project checks that cover other layers, release requirements and user journeys.

- **Evidence.** After a successful full replay, Slop Guard tests two disposable receipt copies against the same candidate. The engine must specifically reject a stale plan and a missing JUnit report. The original stays intact. Current policy must map the source roots for local credit. Real production changes still require measured changed lines.
- **Supply chain.** On uv, Poetry and standalone pnpm or npm projects, check the actual frozen lock, prove that the package manager rejects a stale lock in a dependency-free fixture and check block-style `uses:` references in GitHub workflows. This narrow syntax check covers full Git SHAs, digest-pinned Docker actions and local references. Review other YAML forms, release provenance, dependency audits and cooldowns separately. The negative fixture needs no registry metadata.
- **Architecture.** For Python console scripts declared as `package.cli:main` under `src/package`, scan the other package files (excluding `cli.py` and the top-level `__main__.py` entry point) for direct imports of the CLI or `package.__main__`. The negative check inserts relative imports of each forbidden target in turn into an in-memory copy of the package initializer and requires the same rule to reject each one. Use domain rules, Tach or dependency-cruiser for other boundaries. Dynamic imports and transitive edges need separate checks.
- **Regression cases.** For pytest projects using uv or Poetry, put a named assertion in the real suite. For a CLI, exercise actual output and error behaviour in that measured suite. Separate adoption scripts do not contribute to pytest coverage. Then give the runner a specific fault to reproduce as described below.

### Prove the existing CI in a fresh checkout

Local completion requires the project's own CI command to pass where a new contributor or hosted job would run it. Declare the command the project already uses in `verification/guard-rules.toml` and resume. This Yarn Classic example uses an already populated package cache.

```toml
[ts.ci]
argv = ["yarn", "ci"]
install = ["yarn", "install", "--frozen-lockfile", "--offline", "--ignore-scripts", "--non-interactive"]
```

Use `[python.ci]` for Python, for example `argv = ["pdm", "run", "ci"]` with `install = [["pdm", "lock", "--check"], ["pdm", "sync"]]`. Projects on uv, Poetry, pnpm or npm can omit `install`. Resume binds `adoption.ci`. On every full verification Slop Guard copies the candidate into a fresh checkout, including uncommitted files and excluding ignored ones. Build output, caches and installed packages from the working copy are absent. It runs the install steps, then the command. The command must pass. Slop Guard then adds a syntax error to every production source in that copy and requires the same command to fail.

When the command fails in the fresh checkout, Slop Guard runs it once more in the prepared verification copy. A failure in both reports `ci_failed` with the command's output. Usually the candidate itself fails CI. A command that passes only in a developer's working copy also lands here, because neither copy has that working copy's build output or ignored files. A pass in the prepared copy reports `failed_control`, because earlier verification steps left something there that a new clone lacks.

Slop Guard then changes production numbers one at a time. It raises a numeric literal in a `.py`, `.ts`, `.mts` or `.cts` production source by one, runs the command, and requires a failure. It then lowers the same number by one and requires a failure again. It tries up to 12 numbers per engine, chosen by a stable hash of file, value and occurrence, and stops starting new changes after 120 seconds. A change the command accepts stops verification with `missed_defect` and names the file, line and value. Add tests on both sides of the value where that number changes a result. A day length of 1,440 minutes needs a stay of 1,439 and one of 1,440. When no behaviour depends on a number, declare it.

A change can make the command loop forever. Each changed run is stopped after 30 seconds plus ten times the duration of the clean run, and a stopped run counts as a failure. Slop Guard stops the command together with the processes it started.

```toml
[[ts.ci.equivalent]]
source = "src/retry.ts"
fragment = "backoffMs = 250"
reason = "Tests use a fake clock and never observe the delay"
```

The fragment must appear once in the source, on one line, and contain exactly one number. A stale entry reports `stale_probe`. Each entry is a reviewed exception. Slop Guard lists the count as a warning.

An entry without `to` covers both changes to the number. Often only one of them is harmless. Lowering the floor in `max(0, minutes - 15)` to -1 can leave every fee the same while raising it to 1 does not. Name the harmless value and Slop Guard still tries the other.

```toml
[[python.ci.equivalent]]
source = "src/dockfee/__init__.py"
fragment = "max(0,"
to = "-1"
reason = "Whole days and the capped remainder cancel below the grace period"
```

The changed copies run in several fresh checkouts at once, four by default or fewer on a smaller machine. Each one gets the same frozen install. Before the first change all of them run the unchanged command together. If any fails, the trial runs one change at a time and says so, because a command that shares a port, lock or fixed path can fail beside a copy of itself and look like a rejected change. Set `jobs` in the CI table, from 1 to 8, to choose the number. `jobs = 1` keeps one copy.

The launcher remembers a trial in which every change was rejected, under `trials` in its cache directory. A later verification of identical files, command, install steps and source list runs the clean command and prints `Reused for identical files` in place of the changed runs. Any difference in a tracked or untracked file runs every change again, and so does a new runner with an empty cache. Set `SLOP_GUARD_TRIALS=off` to run every change each time, or to an absolute directory to keep the notes elsewhere. The project's command cannot see the setting.

Keep `install` to the frozen dependency install. Put builds inside the CI command or its scripts. A build step in `install` hides a checkout that fails for a new clone, and Slop Guard warns about one. A check that imports build output before the build runs fails here even when it passes in a working copy that was built earlier. Set `timeout_s` up to 7200 for a slow pipeline. The default is 900. The command must not start Slop Guard verification itself.

Only the scanner's own run earns credit. A script pair named `ci` is ignored. `adoption.local_controls.ci` records a successful replay. During verification the generated adapter runs known suite-independent fast checks (`lint.*`, `lock.*`, `boundaries.*`, `local.*`, `adoption.*` except `adoption.ci`, `challenge.*` except `challenge.scripts`, and `contract.*` when their argv does not reference `{evidence}`) before the measured `suite`, runs custom checks, `installed.*`, `challenge.scripts`, and `{evidence}`-using checks after `suite` and `report.coverage.info`, and runs `adoption.ci` last among checks so stale probes or formatting errors fail before paying for clean CI trials. The task `prepare` steps are separate and can still build for other challenges. With `reuse_preparation` an identical install is shared. A custom runner performs the same sequence itself and reports `adoption.ci`. Confirm separately that the hosted job runs the same command.

### Iterate faster with diagnostic pre-flight commands

Use `guard rules` to test one declared check, probe, contract or CI constant selection directly before running a full `guard resume` or `guard verify`:

```bash
guard rules python challenge.boundaries
guard rules python ci --list
guard rules ts ci --list --json
```

Standalone `guard rules` runs are diagnostic only and never produce receipts or populate the verification trial cache. `guard rules <engine> ci --list` (with optional `--json`) is read-only and previews the sampled constants from the current working tree without executing project code; tracked/untracked differences excluded from a fresh checkout can still shift the sample during real verification. Complete adoption and verification still require `guard resume`, `guard verify` and `guard audit`.

### Declare the checks before writing scripts

Start with `verification/guard-rules.toml`, created by full adoption. Run `guard resume --plan` to inspect new bindings, then `guard resume` to execute them. Keep normal product tests in the measured suite. Most projects need no separate scripts for history, duplication, type checking or installed Python examples.

```toml
[python]
history = "conventional"
duplicate_lines = 8

[[python.api]]
module = "booking"
function = "can_reserve"
args = [10]
kwargs = { available = 10 }
expected = true

[[python.cli]]
command = "booking"
args = ["reserve", "10"]
stdout = "Reservation accepted\n"

[[python.cli]]
command = "booking"
args = ["reserve", "10", "--json"]
json = { accepted = true }

[[python.cli]]
command = "booking"
args = ["reserve", "-1"]
exit = 2
stdout = ""
stderr_contains = "positive"

[python.checks]
properties = ["uv", "run", "--locked", "pytest", "-q", "tests/test_capacity.py"]

[[python.probe]]
capability = "properties"
source = "src/booking/capacity.py"
current = "{{id}} <= available"
defect = "{{id}} < available"
failure = "exact capacity must be accepted"
```

The optional `{{id}}` keeps the comparison valid when the requested quantity is renamed. See [stable edits and feedback probes](ADAPTERS.md#keep-checks-working-through-refactors) and [per-run reuse](ADAPTERS.md#prepare-a-fresh-copy).

Replace the booking example with the project’s own names. Repeat tables for additional journeys. A Python API example calls a public function in a clean wheel installation and checks its JSON-compatible return value, including number and boolean types. It then withholds that export in a second process and requires the import consumer to break. A CLI example names an installed command, checks the exact exit code (default zero) and either exact stdout including newlines or parsed JSON. Stderr must be empty unless `stderr_contains` is supplied. Withholding the executable must break the journey. Keep tests for invalid API inputs, terminal interaction, environment differences and any additional compatibility claims.

Include a successful public invocation with optional arguments omitted. Assert the documented result so a changed default is observable. Reuse an existing example where possible. A command that supplies every option can hide the wrong default. Help, version and invalid input checks do not establish ordinary behavior.

For simple Python console scripts, `contract.live` looks for direct, unconditional `add_argument` calls with explicit `default=` on a single argparse parser in the entry function. Each detected optional flag needs at least one successful installed example that omits it and its aliases. One invocation can cover multiple defaults. Required options are excluded. This check is deliberately narrow. Review subcommands, groups, dynamic configuration, combined short flags, implicit defaults, API signatures and other CLI frameworks explicitly. Choose inputs where the default actually affects the result.

Use `[ts]`, `[ts.checks]` and `[[ts.probe]]` for TypeScript. Installed `api` and `cli` examples currently require a Python wheel. In mixed projects each engine must supply evidence for shared credit. Keep the pinned launcher available. The generated bridge uses the scanner's own Python for Python verification and the pinned launcher for TypeScript.

- **History** validates non-merge subjects in the actual base-to-head range against Conventional Commits. Select `conventional-title` for just the newest non-merge subject. Empty ranges still get a valid and invalid commit in a disposable repository. A hosted squash title or local commit hook needs separate integration.
- **Duplication** compares consecutive trimmed production lines, skipping blanks and imports. Set `duplicate_lines` from 4 through 50. Slop Guard checks distinct and repeated bodies in separate modules. Review exclusions, dependencies and dead code separately.
- **Formatting** runs a supported formatter in a disposable checkout, adds bad spacing to one production file and requires a formatting diagnostic naming that file. Review other roots and lint rules separately. For a custom command, declare a `format` probe targeting a real file in `verification/guard-rules.toml`.
- **Types** uses the existing locked type checker. For a Python project without a preference, consider ty. Alternatively set `types` to an argument array in the engine's checks table. One file in each populated source and test root gets a valid typed call and then an invalid argument. Failure must identify the file and a supported type diagnostic (ty, mypy, Pyright or tsc). Include all roots in the checker and review other build targets.
- **Static checks** on strict Python and TypeScript projects exercise the configured size cap, an inline suppression and a genuinely expired waiver. Resume binds `challenge.static` when the engine's table sets `max_function_loc` and disables no rules. Its pass covers `shape` and `exceptions`, so neither needs a script pair. Review existing shims, live waivers and project-specific conventions separately.
- **Project commands** can replace history, duplication or type checks. Existing task bindings are preserved. Standard capabilities (`duplication`, `history`, `types`) are challenged automatically without a probe (`[checks]` may override their commands); report the invalid subject or the words `Conventional Commit`, and report `duplicate` or `clone detected` for a duplicate block. A bare assertion cannot prove the cause. For other supported source-edit capabilities — including `agents`, `api`, `authorization`, `boundaries`, `browser`, `composition`, `custom-rules`, `database`, `examples`, `feedback`, `format`, `instructions`, `library`, `live`, `mobile`, `performance`, `properties`, `react`, `safe-io`, `supply`, `telemetry`, `terminal`, and `worker` (several of which also offer dedicated built-in declarations below, such as `instructions`, `terminal`, and `startup`/`performance`) — use a named `[python.checks]` or `[ts.checks]` entry (or an existing `adoption.<key>` task binding) with a matching probe, as above. The command must pass on the original, then fail with the specified diagnostic after one unique edit in a disposable copy. Use a distinctive message that an unrelated error cannot produce. Scanner-owned and gate-owned capabilities (`ci`, `conformance`, `evidence`, `exceptions`, `inventory`, `junit`, `mutation`, `ratchet`, `shape`) and external owner-controlled capabilities (`automation`, `benchmarks`, `isolation`, `metrics`, `model`, `ownership`, `proof`, `review`, `rollout`) are not accepted as source-edit probes. A `react` probe should complement TypeScript's `react = true` static policy rather than replace it. Use script pairs only for checks that cannot fit this pattern.

Slop Guard warns about generic failure strings such as `assert`, `AssertionError` or a bare number in probes and regression fixtures. Use a message specific to the behavior, such as `exact capacity must be accepted`. For pytest tracebacks with error lines, the scanner looks for the diagnostic on those lines. A quoted assertion in a source excerpt is insufficient. A declared failure message must be absent from the passing control and present when the injected defect is rejected. A stale edit, unrelated diagnostic or failing control leaves verification incomplete.

### Reuse the scanner for project checks

Start with declarations in `verification/guard-rules.toml`. Run `guard resume` to bind each positive command and its challenge. Use distinct restrictions for distinct risks. For full adoption, justify **composition** and **custom-rules** in each engine's rationale table, including when using scripts. Start from a documented contract, existing test or production code. Identify a concrete mistake the project could make, then choose a check and defect that prove the rule. Preserve domain restrictions such as integer-only amounts even if an import check is easier to write.

Each entry has a repository-relative `source`, a stable literal `evidence` excerpt from that file and a `reason` explaining what would break. Use separate reasons. The scanner checks the citation and catches missing, stale, or repeated justifications. A reviewer still needs to decide whether the rule addresses the cited risk. Cite the project itself, outside `verification/`, `AGENTS.md` and `slop-guard.toml`. The `adoption.rationale_needed` field lists unfinished work. Existing checks still run when a citation is missing. Add the rationale and resume without duplicating the check.

For a Python project with a single CLI module, check whether `adoption.local_controls.boundaries` already covers the composition risk. When it does, put `reuse = "local.boundaries"` inside the composition rationale and resume. No second imports table, probe or script is needed for that rule. The scanner requires all Python production files under that package, the current generated helper, and both exact boundary commands required across the project and observed passing. The audit identifies the reused check in `adoption.local_controls.composition`. If coverage or evidence disappears, composition reopens.

Here the booking README promises programmatic access and offline pricing. The existing boundary protects the API from direct CLI imports. Offline pricing needs a separate restriction. Replace these examples with actual project requirements.

```toml
[python.rationale]
composition = { source = "README.md", evidence = "Python API", reason = "Pricing code must stay independent of the CLI parser.", reuse = "local.boundaries" }
custom-rules = { source = "README.md", evidence = "offline quotes", reason = "Pricing must work with no network access." }

[[python.imports]]
capability = "custom-rules"
source = "src/booking/pricing.py"
forbid = ["http.client", "urllib.request"]

[python.instructions]
required = ["guard verify . --base origin/main", "untrusted", "Escalate"]
max_lines = 60
```

For a wider boundary, a mixed project or another architecture, omit `reuse` and supply a dedicated composition check. An import rule uses `capability = "composition"` in its own `[[python.imports]]` table. Use `[ts.rationale]` for TypeScript. When migrating an existing project, compare scope first. Keep broader checks. For an exact duplicate, replace the composition declaration with the reuse entry, remove only its redundant task bindings and policy areas, retain both local boundary commands, then run full verification and replay. Slop Guard never deletes existing protections automatically.

Each imports table names one production file under a Python source root. The scanner parses direct imports including aliases, relative imports and submodules. Use fully qualified names relative to the configured import root. The challenge injects a forbidden import per table into a disposable checkout. Enforce dynamic imports, transitive dependencies or specific delegation behavior separately.

Use `[ts.instructions]` for TypeScript. Choose exact phrases that carry project intent, operational commands and escalation guidance in `AGENTS.md`. The line limit is optional. Slop Guard removes required guidance to check the rejection. Evaluate whether an unfamiliar agent follows the instructions separately. For more specific behavior keep project commands with matching probes. Remove conflicting bindings explicitly when migrating, including old script pairs. Keep any protections beyond the scope of the replacement.

### Choose inputs that expose mistakes

Check [the layer map and repeated work](TEST_PERFORMANCE.md#decide-which-work-to-keep) before duplicating an example. Make sure the suite exercises normal CLI output and errors in addition to help. A passing installed or terminal journey can still leave the same line uncovered in the suite. Preserve checks of packaging, terminal interactions and distinct failure modes.

Before adding a test, name a plausible wrong implementation and work out where it disagrees with the contract. Try changing an existing example first. Keep a separate example if it protects a different boundary, named regression or public outcome.

Suppose a booking costs 1,000 cents plus 75 cents per extra hour, with a 6% fee on the full amount rounded up. A booking without extra hours costs exactly 1,060 cents and never exercises rounding. One extra hour brings the subtotal to 1,075 cents. The correct total is 1,140. Rounding down gives 1,139 and applying the fee only to the base gives 1,135. One assertion distinguishes all three outcomes. Keep the exact boundary covered too.

Use this method with the project's own rules. For a closed range, try moving ordinary examples to the smallest and largest valid inputs. Check that they still exercise the intended behavior. Try omitted and explicit options that lead to different results, or two operations whose order matters. Check the expected value independently. Apply a narrow defect to a disposable copy, confirm the intended assertion fails, then restore the passing case. Compare earlier protections before accepting a replacement.

During adoption and in performance advice, Slop Guard suggests endpoints for simple range guards with integer literals. It recognizes top-level Python functions that raise on `x < low or x > high` or `not low <= x <= high`, and TypeScript named functions with a first numeric parameter and a single-line throwing guard immediately after the signature. It looks for direct literal calls in test roots and offers up to three hints per engine within a bounded scan. Treat them as leads. Indirect calls, parameterized cases, name collisions, other validation and TypeScript text matching can change the answer. Check the public contract before changing an example. These hints never set a test quota.

### Run terminal journeys without writing a driver

For short CLI commands, prefer `[[python.terminal]]` or `[[ts.terminal]]` in `verification/guard-rules.toml`. Run `guard resume` to bind the cases and the matching terminal probe. The scanner starts a private tmux server with a fresh pane per command, reads completion and status from that pane's identity, and closes the server even on failure. Earlier output and a printed status line cannot complete a later command. Use tmux with the `remain-on-exit-format` option.

```toml
[[python.terminal]]
argv = ["uv", "run", "--quiet", "--locked", "booking", "reserve", "10"]
output = "Reservation accepted"
probe_delay_ms = 1500
budget_ms = 2000

[[python.terminal]]
argv = ["uv", "run", "--quiet", "--locked", "booking", "reserve", "-1"]
exit = 2
contains = "capacity must be positive"
resize = [72, 24]
timeout_ms = 3000
```

Set `probe_delay_ms` on one successful terminal case instead of writing a source probe to simulate a hang. Pick a positive integer that leaves time for real startup. Keep it at or below the inline budget for automatic deadlines, or below the explicit timeout. The challenge first runs all unmodified journeys. It then runs the slow success and hang concurrently on separate private tmux servers in a disposable checkout. Both use real time and the original deadline. The slow control delays that one command before executing its original argument list. The output and exit checks must still pass. A longer delay in a fresh pane must trigger the scanner's own timeout. This tests deadline handling without tying the probe to output formatting. The wait is outside the application. Keep custom probes for failures that must occur after initialization.

Use a command that installs or resolves the actual package in a clean checkout. Keep the launcher quiet for an exact screen comparison. Otherwise a first-time installation can add setup messages to the screen. For Node, use the same fields with a locked project command such as `argv = ["pnpm", "exec", "booking", "list"]`. Arguments are literal. The default exit status is zero. Match the joined terminal screen with `output` (trailing newlines ignored) or a distinctive nonempty `contains`. A PTY combines stdout and stderr. Check exact streams separately with installed CLI contracts.

With `budget_ms` on the same case, omit `timeout_ms` to give the command its entire startup budget plus an allowance for the terminal. Slop Guard times a separate empty interpreter in a private pane with the same resize. The allowance is 250 ms plus three times the measured overhead rounded up to whole milliseconds, capped at 2,000 ms. The slow control and hang share one fresh measurement. Neither the application nor previous runs supply the calibration. The separate startup gate still measures real execution against the exact budget.

An explicit `timeout_ms` wins and must exceed the matching budget. Without either field the default remains 5,000 ms, including when startup is declared separately. Automatic cases accept budgets up to 89,750 ms and cap the deadline at 90 seconds. Keep the journey within 90 seconds. Optional `resize` requests columns and rows after launch. To test a running command, set `interrupt_after` to a readiness message and specify the expected exit and screen. The helper sends Ctrl-C only after seeing that message. An early exit fails. Keep a custom driver for stateful interactions or to prove a layout actually changes. Choose either terminal tables or a custom terminal command for the same engine. The table form needs either `probe_delay_ms` or a matching terminal probe. Omit `checks.terminal` and terminal script pairs.

### Check both sides of a deadline

When optimizing verification, keep the measured command and its startup requirement fixed. Faster observed startup does not authorize a different budget. Report a proposed policy change separately for owner review. Check `performance.budget_changes` before claiming a speedup.

Before tightening a deadline, find the startup budget for the same command. Allow time for the full supported startup plus terminal overhead. Exercise a real delay near the top of that budget and a real hang beyond the deadline. Keep the existing deadline if you cannot demonstrate both a slow success and a failure for the intended reason. Check the public result and exit status, including cleanup. Use a controlled clock for the budget comparison itself.

For a custom terminal or performance probe, inject waits at a stable entry point. Avoid matching a printed message, JSON expression or other presentation detail. Verify that an equivalent formatting edit still passes. When editing source, set `slow` to a distinct replacement of the same `current` fragment. Slop Guard runs the unchanged control, the slow passing control and the failing edit against the same command. Each edit starts from the original text. The failure diagnostic must be absent from both passes. For a real timeout, place `{{once}}` in the slow or defect edit as a boolean expression. It returns true for one caller across processes in that edited run. Each edit has its own marker and must reach it. Put a stable condition for the intended invocation first when order can vary. Leave normal output, errors, interrupts, cleanup and the real deadline under test.

```toml
[[python.probe]]
capability = "terminal"
source = "src/booking/cli.py"
current = "def main() -> None:"
slow = "def main() -> None:\n    import time\n    if {{once}}: time.sleep(1.5)"
defect = "def main() -> None:\n    import time\n    if {{once}}: time.sleep(30)"
failure = "terminal deadline exceeded"
```

Here the first command in the terminal journey is a successful booking. Later invocations exercise other paths at normal speed. For a specific command, use a condition like `if args.action == 'reserve' and {{once}}:` after parsing. Stop on the first intended failure and compare the entire challenge before and after. A shorter hang timeout can still make verification slower when a delay is paid more than once.

The same token works in a Node `[[ts.probe]]` with `process.getBuiltinModule` and a shared local filesystem. Use a condition such as `if ({{once}}) await delay(1500)` inside an async function. Browser and remote processes need their own coordination. The marker establishes that the expression was reached. Review that the intended operation actually waited. Unmarked source edits keep their original semantics.

### Test budget logic without waiting

For a successful, noninteractive CLI case, put `budget_ms` directly on one terminal case. Slop Guard measures the same argument list outside the pane and checks successful exit plus stdout. Use this only when both modes share the expected output. To measure a different command or a project without terminal cases, use one standalone table instead.

```toml
[python.startup]
argv = ["uv", "run", "--quiet", "--locked", "booking", "reserve", "10"]
output = "Reservation accepted"
budget_ms = 2000
```

Use `[ts.startup]` for TypeScript. Supply a positive integer budget below 120,000 ms and either `output` (one final newline optional) or a distinctive `contains` substring. Both forms bind performance automatically. Omit `checks.performance` and the clock probe. The scanner times the real process through exit with a monotonic nanosecond clock. The same comparison must accept the exact limit and reject one nanosecond beyond it. The built-in check includes launcher overhead. Keep custom drivers for interactive, stateful or non-CLI measurements.

For a custom elapsed-time comparison, use a performance probe with `slow_ms` and `defect_ms` instead of a source edit. Both are positive integer milliseconds, with the slow input smaller. The real check runs normally, then Slop Guard appends `--guard-elapsed-ms=N` to the declared command once for each controlled value in a disposable checkout. The lower value must pass and the higher value must fail with the specified diagnostic. Neither passing run may print that diagnostic. Keep these inputs off the normal command line.

```toml
[python.checks]
performance = ["uv", "run", "--locked", "python", "-I", "verification/startup.py"]

[[python.probe]]
capability = "performance"
argv = ["uv", "run", "--quiet", "--locked", "booking", "reserve", "10"]
budget_ms = 2000
slow_ms = 2000
defect_ms = 2001
failure = "startup budget exceeded"
```

Use the exact argument array of the measured command for `argv`, including its launcher. Pair it with an inclusive `budget_ms`. A matching terminal case must have a larger timeout, including when it uses the 5,000 ms default. Slop Guard requires `slow_ms <= budget_ms < defect_ms` and checks the exact budget and one millisecond over it, reusing matching samples. This exercises the comparison without a real wait. Keep the real slow control for the terminal. With older probes that omit both fields, overlapping time limits prompt a review. Slop Guard also compares variants of the same executable behind common `uv run` and `pnpm exec` prefixes or a local virtual environment. It distinguishes Python modules and script paths. It can infer limits from simple local Python drivers with one literal subprocess invocation and an elapsed-time comparison, or a monotonic terminal deadline. These hints are advisory. Dynamic drivers and aliases may be ambiguous. Confirm the script measures the declared command and use the exact binding for enforcement.

Compare elapsed time before rounding for display. An integer conversion can let 2,000.5 ms pass a 2,000 ms budget. For example, a custom driver with a two-second budget can use this check. Both controlled values go through the same comparison as real measurements. The installed command still runs and must return the expected result.

```python
import argparse
import subprocess
import time

parser = argparse.ArgumentParser()
parser.add_argument("--guard-elapsed-ms", type=int)
sample = parser.parse_args().guard_elapsed_ms
start = time.monotonic_ns()
result = subprocess.run(
    ["uv", "run", "--quiet", "--locked", "booking", "reserve", "10"],
    timeout=5,
    check=True,
    capture_output=True,
    text=True,
)
elapsed = time.monotonic_ns() - start
if result.stdout != "Reservation accepted\n":
    raise SystemExit("unexpected reservation result")
if (elapsed if sample is None else sample * 1_000_000) > 2_000_000_000:
    raise SystemExit("startup budget exceeded")
```

Node checks use the same argument with `[ts.checks]` and `[[ts.probe]]`. Use separate probes for other source defects. A controlled time tests the comparison, not actual latency, timer scheduling, PTY behavior or cleanup. Retain the real measurement and a bounded live hang test where those are required. For script pairs, inject a clock at the comparison boundary and prove both outcomes with the same code. Reviewers must confirm that deadline changes include evidence and the workload reflects the supported budget.

Review `adoption.challenged` for independently exercised commands and `adoption.unprobed_checks` for project pairs that still rely on their own rejection fixtures. A challenge runs project code during verification. Audit replays the receipt without rerunning that code. It also challenges Python JUnit skip and count handling, and the mutation threshold when a mutation report is required. Review the runner, rules, commands and fixtures together at merge.

### Reproduce a defect with a measured test

Create `verification/regressions.toml` using the project's actual paths and contract. Repeat `[[case]]` for additional checks. This example assumes a test that checks whether a full reservation is accepted at the exact capacity limit.

```toml
[[case]]
source = "src/booking/capacity.py"
current = "{{id}} <= available"
defect = "{{id}} < available"
test = "tests/test_capacity.py::test_exact_capacity"
failure = "exact capacity must be accepted"
```

Use a unique source fragment and a distinctive substring of the expected assertion message. Run `guard resume`. The generated runner executes the same single, unparameterized pytest case in two disposable copies, first unchanged and then with only that fragment replaced. It requires a pass and the expected assertion failure. An import error, skipped case, ambiguous replacement or unrelated failure fails verification. Keep the case in the main suite. When behaviour changes intentionally, update the reviewed fixture too.

This mechanism tests synthetic faults. Describe historical incidents only when you have real records. For actual merge-base failures use the [regression evidence contract](VERIFICATION.md). Projects with other layouts, extra fixtures or toolchains can use project-specific check pairs instead. Mixed projects need passing evidence from each engine for shared credit. Existing custom scripts and commands are preserved.

## First PR in an existing project

From the target root, use your fetched base branch and actual owners.

```bash
guard assess . --base origin/main
guard adopt . --base origin/main --profile integrity --github --owner @org/team --tasks --agents --plan
guard adopt . --base origin/main --profile integrity --github --owner @org/team --tasks --agents
guard check . --base origin/main
```

- Run `guard assess` without a base for a full inventory. With a base, inspect grandfathered counts, new violations, mandatory blockers and weakening notices. An assessment can complete successfully with findings. The `check` command gates the change.
- Omit `--profile integrity` to start with strict conventions. Integrity relaxes selected size, nesting, module-name and comment rules. Blocking integrity rules still apply. An existing policy keeps its choices.
- Omit `--github` and `--owner` for other CI providers. The GitHub template targets the repository root. In workspaces inspect discovered roots, excluded files, lockfiles and test hooks. Run individual engines for independently configured subprojects and wire their paths into the root workflow.
- Preview shows the actual contents, including any existing policy being extended. Review them locally before sharing. `--agents` creates a short instruction file only when absent. Apply again to resume and recover missing setup. Existing customised scripts, workflows and owner rules need a reviewed merge.
- Review the initial test floor of one. Raise it to the confirmed executed count. Fix mandatory failures in the first PR. Keep eligible historical debt under the Git ratchet without writing a debt baseline.

## New projects

```bash
guard new orders --python --api --postgres --tasks --plan
guard new orders --python --api --postgres --tasks
cd orders
uv lock
uv run --locked pytest
guard check
```

This starter includes a greeting, a small domain test, a FastAPI endpoint and an optional PostgreSQL readiness endpoint. Set `DATABASE_URL` to a disposable database to exercise readiness. Start the API with `uv run --locked uvicorn service.api:app --app-dir src`. The starter tests cover the greeting. Add a real database journey before relying on readiness. Omit `--api --postgres` for plain Python. Use `--ts` for TypeScript or `--python --ts` for both. Run `pnpm install --ignore-scripts`, `pnpm run typecheck` and `pnpm test` for the TS starter. Review and commit generated locks. Initialise Git and establish a base before using differential checks.

## Connect existing verification

Fresh policies use an existing uv or Poetry lock with declared pytest and pytest-cov, or a pnpm or npm lock with declared Vitest and V8 coverage. Generated pytest commands scope coverage with `--cov=<source_root>` (using `.` for root scripts) so subprocess coverage does not record temporary files outside the repository. Existing `[tool.coverage.run]` scoping keys (`source`, `source_pkgs`, `source_dirs`, `include`), `.coveragerc`, `.coveragerc.toml`, `[coverage:run]`, and `--cov-config` preserve bare `--cov`, while scoped `--cov=<target>` in pytest `addopts` omits `--cov` from the generated command. Re-running `guard adopt` upgrades legacy bare `--cov` commands, updates exact generated `--cov=<source_root>` commands when coverage configuration (`include`, `.coveragerc`, `.coveragerc.toml`, `[coverage:run]`, or pytest `addopts`) is added, and preserves customized or drifted `--cov=` runners with a warning. A compatible policy created by an earlier static initializer can gain a missing runner on a later adoption pass. Keep existing custom verification tables. Where the CLI reports a gap, wire the actual project runner using the [verification contract](VERIFICATION.md). A project without a runner receives static CI only.

With `--tasks`, Slop Guard creates a task file and small launchers. The pinned scanner supplies the runner, local checks and installed-package check. Keep the scanner available in the isolated job. For direct invocations of generated stubs (`verification/run-guard`, `verification/check-local`, `verification/check-installed` and `verification/check-rules`), run `bin/guard install` and put `guard` on `PATH`, or export `SLOP_GUARD_LAUNCHER=/path/to/bin/guard` and `SLOP_GUARD_PIN=<40-char-sha>`. The wheel consumer still uses the project's Python interpreter. Run `guard resume --plan` before migrating an existing project. Only recognized generated files are replaced. Preserve your own runners and custom checks.

Map a relevant production directory to named checks in your verification areas and put the corresponding command arrays under the engine's checks table. See [runner examples](skills/slop-guard-adopt/references/runner.md). Keep a baseline area covering every production root. Ensure the runner cannot mutate the candidate or reinvent the scanner's static policy. For a team with existing infrastructure, use the same report contract from your own runner.

```bash
guard plan . --base origin/main --full
guard verify . --base origin/main --full
guard audit . --base origin/main
```

The executing commands are `verify`, `adopt --full`, `resume` and `rules <engine> <key>` (except `guard rules <engine> ci --list`, which is read-only). Isolate them. Use `guard plan`, `guard verify` and `guard evidence` without `--full` for the change-specific inner loop. Verification defaults to `origin/main`. Use the same base and options throughout. `--nightly` selects every portable area and additionally runs any named nightly profile. Schedule it on appropriate runners. It cannot create tests, measure production telemetry or select other environment profiles on its own.

Generated GitHub jobs run pinned static checks, then each configured engine has a separate execution job. A clean job downloads receipts and checks them again with the pinned engines, requiring all producer results. Review toolchain versions, dependency installation and isolation. Require the static and reconcile jobs when present. Set up real code owner reviews and branch protection. These external settings remain the owner's responsibility.

## Verify installed packages

For a compatible locked suite, adoption automatically uses the task runner when it finds Python distribution imports or console scripts, or Node package exports, main or bin entries. Preview the proposed installed check even when omitting `--tasks`. The check keeps the original names in `verification/guard-tasks.toml`. Its identifier includes a digest of those names. A package rename requires a reviewed update. Changes to the root manifest, lock, source roots or verification scripts select the check, as does full verification.

The generated consumer builds a Python wheel with uv or packs a Node project with npm, installs into a fresh temporary directory and tries imports and each command with `--help`. It assumes a POSIX runner. Node installation disables lifecycle scripts. Configure the project build in the task file's `setup` command if the package needs compiled output. Review inferred Python imports, wildcard or conditional exports, nonstandard CLIs and runtime dependencies before running. The initial smoke check covers distribution wiring. Add required assertions for real product outcomes, invalid input and known failures. Library performance, live flows and terminal behaviour still require their own evidence.

### Libraries without a command

A project that ships imports and no console script or `bin` entry needs no command-line program for `live` or `performance`. The task recipe says so and names the package.

For `live`, set `live` under `[python.checks]` or `[ts.checks]` to a command that builds the distribution, installs it outside the source tree, imports the package by its public name and asserts documented results. Include one call with optional arguments omitted. Print a distinct message for each failed assertion and use that message as the `failure` of a `live` probe.

For `performance`, declare a startup case whose command imports the package in a new process and prints one documented result.

```toml
[python.startup]
argv = ["pdm", "run", "python", "-c", "import parcel; print(parcel.price(3))"]
output = "126"
budget_ms = 5000
```

Use `[ts.startup]` for TypeScript with a command that builds when needed and imports the built entry in a new Node process. Neither capability needs a script pair.

Python CLI setup adds a subprocess help test under an existing `tests/` directory and enables subprocess measurement for compatible coverage 7.10+ and pytest-cov 7+ locks. Review warnings for other versions or custom configuration. In disposable copies change help text, add an unexecuted line and rename the installed command. Confirm that the first edit passes and both defects fail. Keep existing custom runners and merge the required checks manually when prompted.

## Resume across sessions

```bash
guard status
guard next --package domain --package formal
guard next --base origin/main --json
guard status --base origin/main --json
guard audit --base origin/main --require-local
guard audit --base origin/main --require-complete
```

Plain `guard audit` checks that configured checks replayed. Use `guard audit --require-local` to check `adoption.local_complete`: fresh full replay across every detected engine, no actionable tasks or outstanding rule rationales, and required, replayed checks for every detected package interface; deferred owner and external decisions are not checked and must still be reported. An empty `adoption.actionable` list alone is insufficient. `guard audit --require-complete` remains the full-adoption completion bar (`adoption.complete`): every selected capability after inventory must have local, verified or enforced evidence, including deferred controls. Both flags return exit code 1 for unmet requirements; passing both applies the stricter `--require-complete` bar. Discovery supplies the inventory. A verified check alone does not establish negative-case coverage. Review the distinction between verified and enforced and confirm actual hosted controls separately.

`adoption.pending` includes deferred capabilities. `adoption.actionable` orders the local work and `adoption.blocked` (`Deferred` in text output) lists decisions or environments the agent cannot supply. There is no in-repo approval file or writable completion list; deferred controls cannot be verified from repository files and require out-of-band owner actions (hosted branch rulesets and maintainers, runner permissions and isolation, dedicated benchmarks, human PR review, operating history, owner sign-off on model scope and formal claims, and deployment or automation permissions). When `conformance` waits for an owner-approved `model`, it is deferred rather than verified and becomes actionable once that dependency clears. `adoption.interfaces` shows the expected check identifiers and names. Continue independent local work while awaiting external input. If CI is unavailable, verify and replay the identical candidate in two disposable clones with the same external receipt directory.

Every unified command accepts `--json` (`guard rules` accepts `--json` with `--list` only). Inspect `capabilities`, `selected`, `needs`, `sources`, `action`, `verify`, `negative` and `owner`. Read the [implementation recipes](skills/slop-guard-adopt/references/implementation.md) for the selected areas. `next` walks the local work in catalogue order after discovery and keeps external decisions visible. `--after` is a cursor, and never changes policy or records completion.

Bare `guard status` reads the repository without replaying receipts, leaving local adoption unconfirmed. Supply `--base` or `--receipts` to request full replay. `audit` always attempts full replay. Local receipts use the private Git directory. To transfer them, provide an existing external directory with `--receipts` on both commands. Preserve both engine receipts and use the same candidate and CI attempt. A stale or missing required report fails replay.

| State | What the command observed |
| --- | --- |
| Unknown | No adequate local evidence. External controls may still exist. |
| Detected | An input such as a dependency declaration, source language or configuration file exists. |
| Configured | A relevant policy setting, verification runner, gate or named check is present. |
| Local | A built-in control passed. See `adoption.local_controls` for its scope and remaining review. |
| Verified | Successful replay demonstrated the corresponding check for this candidate. |
| Enforced | A required check and its corresponding negative fixture were both observed successfully. |
| Not applicable | A reviewed scope entry supplies an explicit reason for an optional practice. |

Use `adoption.<id>` and `adoption.<id>.negative` as required check names to associate evidence with a capability. The second command must assert rejection of a specific bad fixture. Additional unrequested test names give no credit. Native evidence also covers the ratchet, JUnit, named tests, changed-line coverage, mutation and conformance when observed. Mixed repositories require evidence across both engines for a shared state. These are local evidence labels. Unsigned reports cannot establish that a collector is honest, a human has approved a change or a remote branch requires a job.

The optional `verification/scope.toml` records package selection and explicit reasons for inapplicability. Review changes through the same protected paths as the verification policy.

```toml
packages = ["domain", "database", "operations"]

[out_of_scope]
mobile = "The application ships only a desktop web client."
```

Selectable packages include core, Python, TS, library, API, React, browser, database, worker, CLI, agent, mobile, domain, formal and operations. Use lowercase IDs. Discovery uses files and declared root dependencies. Confirm inferred and unselected packages for each workspace. Scope is advisory and cannot disable any engine check. Critical protocols and algorithms need an explicit owner decision before modelling or proving them.

## Migrate legacy `pyproject.toml` policy

Repositories that still store `[tool.slop-guard]` or `[tool.slop-guard-verification]` in `pyproject.toml` can relocate them cleanly to `slop-guard.toml` without executing project code:

```bash
guard migrate . --plan
guard migrate .
```

`guard migrate` preserves unrelated `pyproject.toml` tables, comments, blank lines, and line endings, keeps existing `[ts]` tables in `slop-guard.toml`, adds `"slop-guard.toml"` only when `allowed_tool_configs` was explicitly declared, and removes retired rules such as `shim-budget-exceeded` from `disabled_rules` with a warning. Pass `--tasks` (`guard migrate . --tasks --plan`) to also convert a compatible locked pytest runner to `verification/run-guard` and `verification/guard-tasks.toml` (setting `always_run_suite = true` to preserve direct-runner behavior on checks-only plans). Opaque custom scripts, missing check/report bindings, and competing policies are rejected with exit 2 and zero writes.

## Maintain the setup

Use a new reviewed launcher and run `guard upgrade --plan` before `guard upgrade`. The command can refresh the pin and add producer jobs to an unmodified generated workflow. It preserves custom workflows and refuses automatic removal of producer jobs. Review old static-only workflows separately. Re-run the acceptance and rejection cases, require fresh CI evidence and inspect semantic weakening notices.

When an incident escapes, try to prevent it by design, then a static rule, then an executable example or invariant. Preserve bypasses as negative fixtures. Re-evaluate owner controls, autonomy, observability and recovery readiness against actual operating history. No numerical adoption score substitutes for those decisions.
