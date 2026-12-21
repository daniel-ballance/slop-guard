# Connect a project runner

Use `guard adopt --tasks --plan` first (or `guard migrate --tasks --plan` when relocating legacy `[tool.slop-guard]` policy or converting a compatible locked pytest runner). With a fresh policy and supported test dependencies the CLI connects the adapter; custom `suite` commands with compatible locked pytest or Vitest flags are preserved when merging bindings, and `always_run_suite = true` keeps `suite` running on checks-only plans. For an existing runner either integrate the new commands there or copy the existing suite command into the correct section of `verification/guard-tasks.toml` and select the adapter in the policy. Never make a runner recursively call `guard verify`.

Keep the project lock. Slop Guard recognizes pytest with pytest-cov under uv or Poetry and Vitest with V8 coverage under pnpm or npm. Review scoped type checks and confirm that they cover both source and test roots. For another toolchain, use the example below with the project’s own argument arrays and report flags.

```toml
[python-verification]
runner = ["uv", "run", "--no-project", "--python", "3.12", "python", "-I", "verification/run-guard"]
min_tests = 20

[[python-verification.areas]]
id = "orders"
paths = ["src/orders", "tests/orders"]
tests = ["test_cancelled_orders_only"]
checks = ["adoption.live", "adoption.live.negative"]
profile_checks = { nightly = ["order-stress"] }
```

Keep a baseline area over all production roots. Reuse the existing table and choose a measured floor and exact reporter case names. Use `ts-verification` for TypeScript. Add these entries inside the generated task file's corresponding tables, pointing at real project commands.

```toml
[python]
suite = ["uv", "run", "--locked", "pytest", "--cov=src", "--cov-report=lcov:{evidence}/coverage.info", "--junitxml={evidence}/junit.xml"]

[python.checks]
"adoption.live" = ["uv", "run", "--locked", "python", "scripts/orders_live.py"]
"adoption.live.negative" = ["uv", "run", "--locked", "pytest", "tests/test_live_rejects_bad_response.py"]
"order-stress" = ["uv", "run", "--locked", "python", "scripts/order_stress.py"]

[python.reports]
"mutation.txt" = ["uv", "run", "--locked", "python", "scripts/mutation.py", "{evidence}/mutation.txt"]
```

Use engine-level `prepare` for a frozen install in the producer and each fresh challenge copy. A separate `setup` command runs only in the producer, after preparation. See [custom manager examples](../../../ADAPTERS.md#prepare-a-fresh-copy). The generated adapter orders steps fast-first: `prepare` and `setup`, then known suite-independent fast checks (`lint.*`, `lock.*`, `boundaries.*`, `local.*`, `adoption.*` except `adoption.ci`, `challenge.*` except `challenge.scripts`, and `contract.*` when their argv does not reference `{evidence}`), then `suite`, then `report.coverage.info`, then custom checks, `installed.*`, `challenge.scripts`, and `{evidence}`-using checks, then `adoption.ci` (and any `reuse_checks` aliases sharing its argv), and finally remaining `report.*` commands. For direct invocation of generated stubs (`verification/run-guard`, `verification/check-local`, `verification/check-installed` and `verification/check-rules`), install `guard` on `PATH` with `bin/guard install`, or export `SLOP_GUARD_LAUNCHER` pointing to `bin/guard` together with `SLOP_GUARD_PIN`. The adapter runs argument arrays without a shell. A negative command must return success only after observing the specific expected rejection. A crash, missing dependency or unrelated assertion is a failure. Never emit case names just because the plan requested them.

The engine requests fresh files via `SLOP_GUARD_PLAN`. The adapter writes `checks.xml` from successful commands. Report producers write their own files in `SLOP_GUARD_EVIDENCE`. Provide one command per required extra file, such as `stryker.json`, `mutation.txt`, `conformance.json`, or `regressions.json`. Emit JUnit and LCOV even when full adoption changes no production lines. Keep file paths project-relative for replay. The suite can emit both files. For a suite that generates raw coverage data, configure an export immediately after it runs.

```toml
[python.reports]
"coverage.info" = ["pdm", "run", "python", "-m", "coverage", "lcov", "-o", "{evidence}/coverage.info"]
```

The first full run must demonstrate a measured production line. Make a small behavior-preserving source edit in a disposable copy and run ordinary verification and replay. Check that the actual edited lines are covered. For an installed package, bind the exact check from `adoption.interfaces` to an area covering `pyproject.toml` or `package.json`. Preserve source coverage and test the built artifact outside the checkout. Report the passing case under the same name in `checks.xml`.

Keep live captures outside the temporary evidence directory for separate upload. Redact them before publication.

For a bug fix, run the candidate regression case against the actual merge-base implementation in isolation. Match its assertion message, then require it to pass on the candidate. Preserve the base SHA, failure kind and observed message. Test profile-specific device or paid checks explicitly. `--nightly` runs all portable areas and the configured nightly profile. It does not select unrelated hardware profiles.

Review generated jobs. Run static checks from the pinned scanner. Run project dependencies and commands in disposable environments without production access or a mounted host Docker socket. Require every producer and independent replay on the same candidate. Re-run all jobs on retry. Protect the workflow, runner, task file, policy, scope, manifest, dependencies, shims, and independent acceptance tests through merge rules. Receipts are unsigned. Inspect assertion quality, provenance and effective branch protection separately.
