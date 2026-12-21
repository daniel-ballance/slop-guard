# Implement the selected capabilities

Use the catalogue's exact task, acceptance case, rejection case and owner decision. The packages below compose. Apply only the relevant sections and preserve existing equivalents.

## Architecture and static adoption

Trace one feature from the external entry point through orchestration, domain decisions and adapters. Capture current behaviour before extracting a port or changing a transaction. Move wiring into a composition root. Separate immutable business state from I/O. Quarantine unavoidable upstream workarounds with a lockfile threshold or deadline. Explain the upstream limitation in every shim.

See the [formatter examples and custom probe](../../../ADAPTERS.md). Reuse the project's formatter, linter, type checker, dependency checks and test suite. Keep their scope and review gaps across build targets. Offer defaults only where needed. For Python consider Ruff, ty, Tach including external boundaries, Vulture, ast-grep and Markdown checks. For TypeScript consider strict tsc, type-aware Oxlint, Oxfmt, dependency-cruiser and Knip. Count modules inspected and exercise one known-invalid dependency edge. For React, enable only real UI and hook paths and test a rejected raw effect. Keep edit checks fast, move broad scans and locked supply-chain and history checks to PRs, and protect new dependency approval.

## Reuse scanner checks

Inspect `verification/guard-rules.toml`. Use the generated history and duplication checks. Check that the chosen formatter rejects a misformatted source file and that the type checker rejects real errors in both production and tests. On strict Python projects the scanner also probes function size, inline suppressions and expired waivers. Avoid maintaining duplicate script pairs for these checks.

Declare installed wheel examples with `[[python.api]]` (module, function, args, optional kwargs, expected) and `[[python.cli]]` (command, args, stdout or json, optional exit and stderr_contains). Under `[python.checks]` or `[ts.checks]` map a capability to an argument array for an existing command, such as pytest on a property suite. Add a matching `[[python.probe]]` or `[[ts.probe]]` with capability, source, current, defect and failure. Use a short unique edit and an exact assertion substring. The optional `{{id}}` capture tolerates a renamed identifier. Prefer `[checks]` + `[[probe]]` in `verification/guard-rules.toml` for behavioral and surface checks (`authorization`, `agents`, `telemetry`, `browser`, `react`, `mobile`) before falling back to script pairs, while preserving independent acceptance, device profiles, and owner decisions; prefer a `feedback` probe over a separate mutation script. A `react` probe should complement TypeScript's `react = true` static policy rather than replace it. A script that quotes a local variable name fails the rename trial in `challenge.scripts`, and so does a probe whose `current` or `defect` names one. Declare the existing CI command under `[python.ci]` or `[ts.ci]` so Slop Guard can run it in a fresh checkout and against sampled constant changes. Make every negative script call its positive check. Keep literal citations stable across refactors. See ADAPTERS.md for ordered lock checks, `reuse_preparation` and `reuse_checks`. See the declarative example in ADOPTION.md. Keep normal product tests in the measured suite and use the scanner's independent challenges before writing any extra harness.

## Acceptance and runtime

Read `adoption.local_controls` before writing duplicate checks. For compatible Python projects add `[[case]]` entries in `verification/regressions.toml` with `source`, `current`, `defect`, `test` (a single pytest node ID) and `failure` (the expected assertion substring). Run `guard resume` to test both copies. Keep synthetic faults distinct from actual incident history.

Start from a user-observable result independent of the existing implementation. For each area specify paths, downstream consumers, representative cases, invariants and missing evidence. Capture a minimal counterexample for each discovered failure. Do not turn a change-wide coverage metric into a claim about assertion quality.

- **Library and domain** — Install a built wheel or package in an empty consumer. Assert the public contract. Generate structured inputs and state sequences with Hypothesis or fast-check, shrink failures and preserve examples. Mutate critical logic and count every mutant.
- **API, database and worker** — Run the built service against disposable real dependencies. Use bounded readiness checks, validate permissions and negative cases, verify durable effects independently, race conflicting writes, restart and replay a request. Test migrations from populated prior releases and rehearse recovery. Measure query counts and duplicate side effects.
- **Browser and React** — Drive the real built UI on desktop and mobile. Exercise keyboard navigation, observable form completion and error states. Inspect accessibility, console, network, CDP metrics, screenshots and Playwright traces. Use an independent read for durable results.
- **CLI and mobile** — Exercise the packaged CLI in a real PTY, including resize, interrupt, exit status and cleanup. Run device-specific journeys under explicit profiles. Keep portable checks required. Missing hardware is an outstanding verification need.
- **AI agents** — Use deterministic model doubles. Assert tool permissions, effects, budgets and redaction with untrusted input. Keep costly provider runs separate and authorized.
- **Telemetry and performance** — Capture decoded OTLP spans and logs. Require a positive signal and absence of canary secrets. Check deterministic budgets in PRs. Run statistical comparisons and sample profiles on equivalent dedicated hardware. Monitor real latency, errors, startup and memory after release.

## Critical logic and formal work

Agree model scope and invariants with an owner before opting in. For a concurrency protocol model actors, transitions, bounds and environmental assumptions. Regenerate the bounded graph, replay transitions on real implementation state, compare independently generated traces and detect known faulty variants. Bind covered inputs to the protected manifest. For a small law, prove it in the selected system and check correspondence with the implementation. Report remaining assumptions and unmodelled behaviour.

## Governance and production

Keep prose to intent, commands, escalation and capability boundaries. Review artifacts for routine changes and actual diffs on high-risk surfaces. Turn recurring failures into design changes, executable rules or permanent regression cases. Measure first-pass green, flakiness, escaped defects, reverts, failed changes, rollbacks and suppressions. Review the denominator and observation period before changing autonomy.

Prepare staged rollout and recovery exercises. Include flag expiry, canary stop criteria, data recovery, audited and deduplicated triggers, least privilege, budget limits, exclusions and a tested kill switch. Record external controls you could not inspect as unknown. A working sandbox exercise grants no production permissions.

Exercise a successful installed call with optional arguments omitted. Assert documented defaults and pick inputs that expose a wrong default. Before tightening any deadline, require the same check to pass a slow valid operation inside the supported budget and reject one outside it for the intended reason. Add a distinct `slow` replacement alongside `defect` in a terminal or performance probe, or demonstrate both outcomes in the script fixture. Keep the original deadline without that evidence.

Guard a repeated injected wait with `{{once}}` in the source edit. For budget logic, use a performance probe with `slow_ms`, `defect_ms` and `failure`. The declared command receives `--guard-elapsed-ms=N` in the two controlled cases. Keep real measurements, live hang and cleanup checks. Compare the cost of the whole challenge. See ADOPTION.md.
