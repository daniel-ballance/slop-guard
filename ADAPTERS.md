# Slop Guard adapters

A project chooses its tools. Slop Guard defines the outcome and checks the evidence. Versioned catalogues describe formatters, type checkers, test suites and package managers. You can connect a new stack in the project and use the bundled definitions as examples.

## Connect a project

Run `guard adopt --full --plan` or `guard resume --plan`. Inspect the proposed command, working directory, included paths and exclusions. Keep the existing format, lint and type checks. Check the selected package manager and suite first. After execution, look for JUnit and LCOV in the replayed evidence and for the matching positive checks and challenges. Format and type probes need no extra test files.

With the generated runner, existing task bindings take priority. Next come recognized read-only commands from package scripts or literal Python workflow steps, then configuration and active dependencies for the engine. A dependency in another language or an inactive group cannot supply a check. Ambiguous choices produce a warning. Choose explicitly in the appropriate checks table. Discovery reads data without executing scripts, installing packages or changing project settings.

### Keep your test command

When you use the generated adapter, put the project's command and any report conversion in `suite` in `verification/guard-tasks.toml`. Keep this exact launcher in the existing `[python-verification]` or `[ts-verification]` section of `slop-guard.toml`.

```toml
runner = ["uv", "run", "--no-project", "--python", "3.12", "python", "-I", "verification/run-guard"]
```

The launcher selects the isolated scanner runtime. Your suite can still use PDM, Yarn or another project tool. Substituting `python3` or `pdm run python` for the launcher selects custom runner handling. If you intentionally maintain your own runner, keep it and follow the [runner contract](skills/slop-guard-adopt/references/runner.md).

Compatible custom `suite` commands in `verification/guard-tasks.toml` (such as locked `pytest` invocations with extra coverage or reporting flags like `--cov=src/pkg`, `--cov-fail-under=85`, `-q`, or a recognized locked `python -m coverage lcov` exporter under `[python.reports]`, and locked Vitest invocations under `pnpm` or `npm`) are recognized automatically so `guard adopt --tasks` and `guard resume` can preserve your `suite` while inserting missing `installed.*` checks. Set `always_run_suite = true` under `[python]` or `[ts]` in `verification/guard-tasks.toml` when you want `suite` to execute even on checks-only verification plans (for example after migrating from a direct runner with `guard migrate --tasks`).

Check `guard resume --plan` for new `challenge.*` bindings. A preserved task file can still receive additions. After replay, `adoption.challenged` lists scanner challenges and `adoption.unprobed_checks` lists project checks without that independent evidence. Confirm that the type checker covers every declared source and test root, including any verification scripts you classify as tests.

If you filled in an empty `suite` for a generated adapter, run `guard resume --plan` to preview the launcher and bindings, then `guard resume` to apply them. A missing or changed launcher can leave automatic challenges disconnected. Review the exact runner shown in the plan. Intentional custom runners can implement the contract directly.

### Choose a starting point

| Project lock | Measured suite | Example check |
| --- | --- | --- |
| `uv.lock` | pytest with pytest-cov | `uv run --locked ty check` |
| `poetry.lock` | pytest with pytest-cov | `poetry run mypy --show-error-codes src tests` |
| `pnpm-lock.yaml` | Vitest with V8 coverage | `pnpm exec tsc --noEmit` |
| `package-lock.json` | Vitest with V8 coverage | `npm exec --offline --no -- tsc -p tsconfig.tests.json --noEmit` |

Install dependencies with the project's manager. For example, run `poetry check --lock` and `poetry install`, or `npm ci --ignore-scripts`. Include the extras required by CI. The pinned scanner itself uses uv and adds pnpm for TypeScript. These tools can coexist with the project's manager.

- **Python** uses active dependency groups. Slop Guard can reuse literal `poetry run` and `uv run --locked` commands in root GitHub Actions steps, including paths for Black, Ruff, isort, Flake8 and mypy. Inspect the preview for inherited scope. For Poetry, a single declared `--extras NAME` shared by recognized install steps carries into generated CI and disposable probes. Review optional groups, matrices, shell wrappers and alternate working directories manually.
- **TypeScript** respects the chosen lock and compatible `packageManager`. With two locks, review `[ts].authoritative_lockfile`. A script such as `"typecheck": "tsc -p tsconfig.tests.json"` keeps its project and gains `--noEmit`. With npm and a literal `vitest run` or `vitest run --coverage` test script, verification uses `npm test --` so the project's pretest build still runs. Review lifecycle scripts before executing project code. For other npm test scripts, bind the suite explicitly.
- **Other stacks** can use a [custom runner](skills/slop-guard-adopt/references/runner.md). Keep the command that exercises the product. Send JUnit and LCOV to the attempt's evidence directory. Bind the actual lock check and prove it rejects a stale lock in a disposable copy. A missing runner or unresolved manager leaves work pending.

### Prepare a fresh copy

For a manager outside the catalogue, keep its lock and add the frozen preparation steps under the engine in `verification/guard-tasks.toml`. This Yarn Classic example uses an already populated package cache.

```toml
[ts]
reuse_preparation = true
reuse_checks = true
prepare = ["yarn", "install", "--frozen-lockfile", "--offline", "--ignore-scripts", "--non-interactive"]

[ts.checks]
"adoption.format" = ["yarn", "style"]
```

The task adapter runs `prepare` once before the optional job-only `setup`, known suite-independent fast checks (`lint.*`, `lock.*`, `boundaries.*`, `local.*`, `adoption.*` except `adoption.ci`, `challenge.*` except `challenge.scripts`, and `contract.*` when their argv does not reference `{evidence}`), `suite` (plus `report.coverage.info`), custom checks, `installed.*`, `challenge.scripts`, and `{evidence}`-using checks, `adoption.ci` (and any `reuse_checks` aliases sharing its argv), and remaining reports. For fast rule or constant iteration outside a full run, use the [diagnostic pre-flight commands](ADOPTION.md#iterate-faster-with-diagnostic-pre-flight-commands). By default each scanner challenge prepares its own disposable checkout before the passing control and any edit. Python regression cases also get the preparation command in each isolated copy. Internal static, history and duplication fixtures need no project install. Keep the command repeatable, free of evidence paths and independent of another checkout's installed packages. Cache downloads across jobs. Keep separate installed environments. A failed install stops the challenge. Preview and evidence replay execute no preparation.

An explicit command replaces automatic challenge preparation. Recognized managers still run their lock check. With PDM, sync alone can warn and succeed on an outdated lock. Use an ordered list of commands. Any failure stops preparation before the next step.

```toml
[python]
prepare = [["pdm", "lock", "--check"], ["pdm", "sync"]]
reuse_preparation = true
reuse_checks = true
```

Enable `reuse_preparation` for deterministic installs that produce self-contained project files. The first scanner challenge with the same preparation steps saves a private copy after a successful install and before running its control. Later challenges restore independent copies at the same path so virtual environment scripts keep working. The snapshot lasts one runner invocation. Changes to checked-out inputs invalidate it. The main suite and standalone regression cases prepare separately. Leave this off for per-challenge setup, external state, background services or installs whose outputs cannot be copied. Keep installation outside startup measurements.

Enable `reuse_checks` when positive commands are read-only and the same arguments mean the same assertions. The task runner executes identical positive `adoption.*` and `installed.*` argv once per invocation. It reports every required name and records the original in `performance.reused_checks`. Each negative check, injected defect and passing challenge control still runs. Leave it off for stateful or deliberately repeated checks. Neither option reuses past evidence.

Reuse compares direct task arguments. If `examples` and `feedback` both run the same suite, put those commands in `verification/guard-tasks.toml` as shown below. Keep their separate probes in `verification/guard-rules.toml` and remove the two command declarations there. Commands declared in the rules file run through different scanner arguments for each capability.

```toml
[python.checks]
"adoption.examples" = ["pdm", "run", "test"]
"adoption.feedback" = ["pdm", "run", "test"]
```

One Yarn, Bun or npm shrinkwrap lock allows ordinary TypeScript checks and dated shim reviews. Version-based retirement requires a supported resolver. Conflicting locks, malformed supported locks and missing declared locks still block. Shims have no count limit.

### Prove the lock check

In `verification/guard-rules.toml`, use the project's actual frozen command and change a single dependency request in the disposable manifest. Keep the lock intact. This example uses the diagnostic observed with Yarn Classic 1.22.22 in offline mode.

```toml
[ts.checks]
supply = ["yarn", "install", "--frozen-lockfile", "--offline", "--ignore-scripts"]

[[ts.probe]]
capability = "supply"
source = "package.json"
current = '"prettier": "3.6.2"'
defect = '"prettier": "^3.6.2"'
failure = "Your lockfile needs to be updated"
```

Choose a new range that contains the locked version and lacks its own entry in this lock. Requesting an uncached version can trigger a cache miss that mentions the lockfile. Verify that a warm cache produces the same lock error.

For PDM, keep both preparation commands above and challenge the read-only check in `verification/guard-rules.toml`. Substitute a real dependency from your manifest.

```toml
[python.checks]
supply = ["pdm", "lock", "--check"]

[[python.probe]]
capability = "supply"
source = "pyproject.toml"
current = "coverage>=7.6,<8"
defect = "coverage>=7.5,<8"
failure = "Lockfile doesn't satisfy the project requirements"
```

If the command already lives in the task file as `adoption.supply`, keep it there and add only the probe. For Python, target `pyproject.toml` and match the locked tool's actual diagnostic. The unmodified manifest must pass. A missing executable, an unavailable package cache or any unrelated error must fail the challenge. Separately review dependency approvals, upgrade checks, action pins and shim retirement.

### Keep checks working through refactors

Choose the shortest unique expression that isolates the behavior. Use a stable public contract for rationale evidence. For a named regression use `feedback` with the existing test command and a scanner probe. This example checks that a booking at exact capacity succeeds.

```toml
[python.checks]
feedback = ["pdm", "run", "python", "-m", "unittest", "tests.test_booking"]

[[python.probe]]
capability = "feedback"
source = "src/booking.py"
current = "{{id}} <= capacity"
defect = "{{id}} < capacity"
failure = "exact capacity must be accepted"
```

Use the same fields under `[[ts.probe]]` for TypeScript. The optional `{{id}}` captures one identifier in `current` and reuses it wherever requested in `defect` or `slow`. Fixed text still matches literally. If the expression disappears, appears twice or resolves to an unchanged edit, verification fails. This is a text match, so choose an expression specific to the code under test. Keep supply probes literal. Python regression cases support the same capture.

The same declarative `[checks]` + `[[probe]]` pattern applies across supported project-owned capabilities, including behavioral and surface checks such as `authorization`, `agents`, `telemetry`, `browser`, `react`, and `mobile`. To migrate from a hand-written script pair (`verification/adoption/<key>{,.negative}.*`), choose one of two clean paths. If you keep `adoption.<key>` in `verification/guard-tasks.toml`, add only the matching `[[probe]]` in `verification/guard-rules.toml`, run `guard resume`, confirm `<key>` appears in `adoption.challenged`, and then delete the old negative script file (`verification/adoption/<key>.negative.*`) along with its task and policy bindings when the probe proves the same fault (if the positive command still points at `verification/adoption/<key>.*`, move that script out of `verification/adoption/` or into `[checks]` so `provision` does not warn about a missing negative sibling). If you move the positive command into `[python.checks]` or `[ts.checks]` in `verification/guard-rules.toml`, remove both script files (`verification/adoption/<key>.*` and `verification/adoption/<key>.negative.*`) and both existing task bindings (`adoption.<key>` and `adoption.<key>.negative`, plus their `slop-guard.toml` policy areas) before resuming so `provision` neither re-binds the negative script nor raises a reconciliation error for the stale binding. In mixed-engine repositories, each engine must confirm `<key>` for shared challenge credit. Preserve any distinct checks, and try renaming a local variable before handing off the result.

A **Fragile probe** note suggests a shorter expression or a single `{{id}}` capture when a literal assignment or arithmetic edit depends on a local name. The suggested edit must match once and yield identical defective source on this checkout. Review the suggestion and rerun the challenge after a representative rename. A diagnostic that names the old variable may also need a stable, specific replacement. This heuristic skips lock edits, slow variants, ambiguous matches and large files.

A separate mutation or check script can break the same way. A **Fragile script** note names a project script that quotes a production expression containing a local variable, such as `'days * 1200'`. Once the project [declares its CI](ADOPTION.md#prove-the-existing-ci-in-a-fresh-checkout), `challenge.scripts` tests this directly. In a disposable prepared copy Slop Guard renames those local variables, confirms the project's CI still passes, then runs each project check that uses the script. A check that now fails stops verification with `brittle_check`. If CI itself fails after the rename the trial is inconclusive and passes.

The same trial covers declared probes. When `current`, `defect` or `slow` contains a local variable name from the probe's source, resume binds `challenge.scripts`. Slop Guard renames those variables in the disposable copy, confirms CI still passes, and reruns the probe against its positive command. A probe that goes stale, or whose defect now fails for another reason such as an undefined name, stops verification with `brittle_check`. Capture one name with `{{id}}` in `current`, shorten `current` to text without local names, and keep other local names out of `defect`. Without a declared CI the same finding appears as a **Fragile probe** note. A probe that names a local earns credit only while `challenge.scripts` is required and passes.

Match the expression without the local name, such as `* 1200`, or capture the name with a pattern such as `(\w+) \* 1200`. Better, move the edit to a probe with `{{id}}`. In a custom script, compare the file text immediately before and after each edit. A comparison with the Git baseline reports an edit that matched nothing as a surviving mutant once any other change is present.

### Examples from working projects

| Project | Read-only command | What to reuse |
| --- | --- | --- |
| [Python service](reference/pyproject.toml) | `uv run --locked ruff format --check .` | The [verification step](reference/scripts/check.py) checks formatting separately from fixes. Keep lint and import checks separate. |
| [TypeScript service](reference-ts/package.json) | `pnpm exec oxfmt --check src tests scripts` | The [check script](reference-ts/scripts/check.ts) calls the project's scoped formatting script. Keep its [configuration](reference-ts/.oxfmtrc.json). |
| Biome project | `pnpm exec biome ci src tests` | One command can cover formatting and lint. A dedicated lint script can still run. Explicitly disabling the root formatter leaves lint available. |

For the Biome example, this is the entry in `verification/guard-tasks.toml`. Add the key to the existing table.

```toml
[ts.checks]
"adoption.format" = ["pnpm", "exec", "biome", "ci", "src", "tests"]
```

The scanner runs the command in a disposable checkout, adds bad spacing to one production file in scope and runs the same command again. The original must pass. The edited run must exit with an error, name the file and include a known formatting diagnostic. A missing program, a lint-only command or an excluded sample cannot prove formatting. Review other roots, file types, lint rules and exclusions separately.

### Bring a different tool or scope

Use the existing locked runner and a read-only argument array. For example, a team may deliberately check just `src` with Ruff. Slop Guard can probe a literal relative path automatically. Use a project probe when the team needs to choose the exact defect or uses a different command.

In `verification/guard-tasks.toml` use the team's actual command.

```toml
[python.checks]
"adoption.format" = ["uv", "run", "--locked", "ruff", "format", "--check", "src"]
```

To override the automatic sample, describe one change that must fail in `verification/guard-rules.toml`.

```toml
[[python.probe]]
capability = "format"
source = "src/rates.py"
current = "{{id}} = 42"
defect = "{{id}}=  42"
failure = "unformatted: File would be reformatted"
```

The command must pass before the edit. After the edit it must fail, name `rates.py` and report the formatting diagnostic. Test the negative check itself by making the tool raise an unrelated error. That run must fail verification too. A project-authored positive and negative pair remains visible in `adoption.unprobed_checks` until the scanner can demonstrate the rejection.

Choose a fragment that occurs exactly once in a real file. After a refactor, update both `current` and `defect` to preserve the same behavioral difference. Use a diagnostic from the installed version that appears only after that change. The example uses Ruff 0.17.8. For TypeScript use `[ts.checks]` and `[[ts.probe]]`. Replace the command, file, edit and diagnostic together. This route works without adding a tool to Slop Guard. For a different test runner or package manager, follow the [runner contract](skills/slop-guard-adopt/references/runner.md). Run project code in an isolated job.

Review `guard resume --plan`, run `guard resume` and inspect the replayed checks and remaining work. A second preview should leave a stable setup unchanged. A successful format probe covers one defect. It cannot certify the rest of the project or satisfy owner decisions.

## Extension contract

| Part | Owns |
| --- | --- |
| Core | The pinned scanner, policy, command binding, differential ratchet, disposable edits, evidence validation, replay and adoption verdicts |
| [Capabilities](src/slop_guard/adoption/blueprint.toml) | The requirement, applicability, prerequisites, acceptance and failure cases, implementation guidance and owner decisions |
| [Adapters](src/slop_guard/adoption/catalogue.py) | Tool signals, allowed arguments, expected failures, lock operations and report formats |
| Examples | Working configurations and commands that explain how to satisfy a requirement with a particular stack |

### Add a built-in adapter

Keep definitions in the reviewed scanner. Each catalogue declares `version = 1`, a capability and per-engine tables. Start with a working entry for the closest tool. The [suite and manager loader](src/slop_guard/adoption/stacks.py) and [tool loader](src/slop_guard/adoption/tool_specs.py) validate the tables before discovery.

| Catalogue | Define | Verify in a disposable project |
| --- | --- | --- |
| [Type checkers](src/slop_guard/adoption/type_checkers.toml) | `types` uses a command, diagnostic fragments, optional config names, scope keys or project flags. | A valid call passes. An invalid argument fails with the expected diagnostic and filename in each sampled source and test root. An excluded root must fail the challenge. |
| [Suites](src/slop_guard/adoption/suites.toml) | `junit` names the runner, required coverage packages and arguments for fresh JUnit and LCOV. An optional script form describes how to pass reporting flags through a package script. | Replay the evidence, preserve required cases and the measured floor, then remove a report and check rejection. |
| [Package managers](src/slop_guard/adoption/managers.toml) | `supply` names the lock, runner prefix, check, fixture creation and stale-lock diagnostic. Optional install, preparation and bootstrap commands support clean jobs. | Start with a current lock. Change a dependency in the fixture and require a specific lock mismatch. A failed install or missing registry cannot establish this. |
| [Formatters](src/slop_guard/adoption/formatters.toml) | `format` defines read-only checks and diagnostics. | Inject bad spacing in a file inside the actual scope and confirm the formatter identifies it. |

A tool with different lock semantics, manifest structure or report formats also needs code for that behavior. For example, npm uses a local file dependency in its stale-lock fixture. A new lock format used for shim retirement needs its own version reader and a retirement test. Keep project-specific work in the runner until those behaviors are supported.

### Formatter catalogue v1

The [loader](src/slop_guard/adoption/tool_specs.py) reads one TOML file shipped with the reviewed scanner. Set `version = 1` and `capability = "format"`. Each table is named by engine and package. Quote scoped package names. A binary identifies one adapter within its engine. For example, the entire Prettier definition is as follows.

```toml
[ts.prettier]
command = ["prettier", "--check", "."]
configs = [".prettierrc*", "prettier.config.*"]
section = "prettier"
check_flags = ["--check", "-c"]
diagnostics = ["code style issues"]
```

- `command` and `diagnostics` are required nonempty arrays of strings. The scanner supplies the locked launcher. The adapter supplies the binary and arguments, plus possible case-insensitive diagnostic fragments.
- Python matches the command and accepts literal relative paths in place of the final `.`. The engine recognizes root tool files and `[tool.<package>]`. For a multipurpose tool, `format_section` identifies the explicit subsection that signals formatting intent. Ruff can still lint while Black formats.
- TypeScript uses root `configs` with an optional trailing wildcard and an optional `package.json` key named by `section`. Require either one of `check_flags` or a first subcommand in `modes`. Allow additional read-only switches in `flags`. Remaining arguments must be literal relative paths. Shell fragments, glob arguments, parent traversal and unknown flags require manual review.
- `combined` lists modes that also lint. Pair a separate `lint_mode` with a dotted `enabled` key for root JSON or JSONC opt-outs. The scanner keeps that mode out of formatting challenges.

Unknown versions, malformed fields and duplicate binary identities fail loading. Review the semantics of every allowed switch and diagnostic when adding a definition. The catalogue cannot authorize a shadow config, install a dependency, mark a check successful or set a test floor. Project files cannot register scanner plugins. Executable project extensions use the existing verification runner, with independent receipt validation in a clean job.

### Compatibility requirements

Keep test floors, required cases, regression checks, installed-package verification, live journeys, performance budgets and evidence replay intact. Check that an upgrade adds only missing requirements and that missing, stale or wrongly bound evidence receives no credit. The [compatibility tests](tests/test_adoption_tools.py) exercise the two reference stacks and the Parcelpost upgrade. The [launcher test](tests/adoption.sh) exercises pinned setup and replay.

Keep dependency approval, frozen installs, stale-lock checks, release cooldowns and audit jobs in their existing layers. The formatter adapter never changes dependency versions. `guard upgrade` updates Slop Guard wiring. Dependency upgrades remain with the project and its package manager.

Shims have no count limit. Each workaround stays in its configured quarantine with a concrete `SHIM(package):` explanation and a `Remove when:` version threshold or review date. Dependency upgrades can trigger retirement. Expired shims still block under the ratchet. See the [Python shim](reference/src/refsvc/_shims/pydantic_sentinel.py) and [TypeScript shim](reference-ts/src/_shims/stryker-ts7-compat.ts).
