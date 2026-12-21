# High-Trust Agentic Engineering — Concept Blueprint

A conceptual framework for shipping high volumes of agent-authored code without sacrificing quality, performance, security, or product coherence.

Core thesis: **Don't automate a low-trust loop—and never let an agent grade its own homework.** Invest first in an environment where agents produce good code by default, prove their own work against protected guardrails, and graduate gradually toward higher autonomy.

---

## The Inverted Trust Pyramid

Prioritize effort from **top to bottom**—moving guardrails out of expensive, probabilistic prose/human review and up into cheap, deterministic enforcement. Guardrail integrity wraps the two layers that produce machine verdicts, because a check the agent can weaken, skip, or fake is not a guardrail.

```text
  HIGHEST LEVERAGE · CHEAPEST · DETERMINISTIC  (Spend most effort here)
  ┌──────────────────────────────────────────────────────────────────────┐
  │ 1. ARCHITECTURE & CODEBASE   "Make good code the path of least       │
  │                               resistance."                           │
  ├──────────────────────────────────────────────────────────────────────┤ ┐
  │   2. STATIC GUARDRAILS       "Make bad code fail before it runs."    │ │
  ├──────────────────────────────────────────────────────────────────────┤ │  GUARDRAIL
  │     3. VERIFICATION          "Make the agent prove it works."        │ │  INTEGRITY
  │        a) Example tests            b) Property & stateful tests      │ │
  │        c) Live runtime             d) Mutation testing               │ │  "Keep every
  │        e) Model checking (opt-in)  f) Formal proofs (opt-in)         │ │   check and its
  ├──────────────────────────────────────────────────────────────────────┤ ┘   evidence honest."
  │       4. PROSE & SKILLS      "Guide judgment—sparingly."             │
  ├──────────────────────────────────────────────────────────────────────┤
  │         5. HUMAN REVIEW      "Judge intent, taste & high-risk diffs."│
  └──────────────────────────────────────────────────────────────────────┘
  LOWEST LEVERAGE · MOST EXPENSIVE · PROBABILISTIC  (Minimize time here)
```

---

## Three Axes: Layer, Tier, and Integrity

Every check in this blueprint answers three separate questions. Keeping them apart avoids the common mistakes of calling unit tests "static analysis", calling property tests "formal verification", or treating performance as a single rung.

* **Layer — what kind of evidence is it?** Layers are ordered by leverage and determinism. Layer 2 inspects code without running it. Layer 3 runs it. Layers 4 and 5 rely on judgment. Anything that executes code belongs in Layer 3, even when it runs on every edit.
* **Tier — when does it run?** Tiers are ordered by wall-clock cost. Cheaper checks run earlier and more often:
  * **Tier 1 · Fast inner loop:** every edit and pre-commit — zero human interrupts so agents iterate fast and self-correct.
  * **Tier 2 · PR merge gate:** every pull request — differential ratchet, verification evidence, and PR-boundary owner review (`CODEOWNERS`) for guardrail changes.
  * **Tier 3 · Heavy / nightly:** nightly, pre-release, touched critical paths, and opt-in formal checks.
* **Integrity — can the verdict be trusted?** Integrity is not a layer or a tier. It protects the rubric, the ratchet, and the reports that Layers 2 and 3 produce. See [Guardrail Integrity](#guardrail-integrity--keep-every-check-honest).

| Layer | Tier 1 · every edit | Tier 2 · every PR | Tier 3 · nightly / opt-in |
| :--- | :--- | :--- | :--- |
| **2. Static** | Format, lint, types, boundaries, shape, comment and escape-hatch bans | Plus dead-code and duplication scans, supply-chain audits, commit-message checks | — |
| **3. Verification** | Example tests, fast property suites | Plus integration, full property suites, live runtime proof | Mutation testing, model checking, proofs, statistical benchmarks and profiles |
| **Integrity** | Local guard run under working policy | Differential ratchet, semantic weakening notices, `CODEOWNERS` PR review, JUnit gates, conformance reports | Mutation score gates, formal model regeneration |

Three costs drive the ordering, and they do not always agree:

* **Run cost** decides the tier. Formatting takes milliseconds; mutation testing takes hours.
* **Authoring cost** decides how widely a technique is applied. A proof may recheck in seconds but take days to write, which is why Layers 3e and 3f are opt-in.
* **Per-session token cost** decides how much prose to keep. Prose is cheap to write but is paid for in context every session, and it gives the weakest guarantee—which is why Layer 4 sits near the bottom despite being the fastest to add.

**Performance and observability cut across every layer** rather than forming one: static bans in Layer 2, runtime budgets in Layer 3c, statistical benchmarks in Tier 3, and production telemetry in the Outer Loop. See [Operating Rule 4](#4-slice-performance--observability-across-the-pyramid).

---

## The 5 Layers

### 1. Architecture & Codebase — *Shape what the agent imitates*

* **Principle:** Your codebase is an agent's largest input. Agents copy whatever patterns already exist—so hacks, workarounds, and deprecated code spread like weeds.
* **Practice ("Gardening"):**
  * Keep established patterns clean and consistent so agents imitate good code by default; use a single **composition root** to wire dependencies rather than letting layers reach across boundaries.
  * Encode engineering taste into opinionated internal frameworks and APIs so even non-specialists ship safe code.
  * Provide **context through directory structure** (e.g., strict separation between pure domain logic, persistence, outbound clients, and inbound delivery interfaces).
  * Categorically **ban high-nuance footguns** in product code (e.g., raw `useEffect`, implicit ORM lazy loading, ambient globals) and enforce **deep immutability** on domain models.
  * **Quarantine unavoidable upstream workarounds** in a dedicated shims boundary with explicit, verifiable retirement conditions—never scatter ad-hoc hacks through core code.
  * Design **fast paths and safety by construction**—streaming interfaces, explicit transaction ownership, idempotency, timeouts, retry budgets, bounded concurrency, and authorization boundaries.
  * Emit **vendor-neutral OpenTelemetry signals** (correlated traces, metrics, structured wide events) with **centralized secret/PII redaction** before telemetry leaves the process.

### 2. Static Guardrails — *Zero-token enforcement*

* **Principle:** Any constraint a machine can verify deterministically without running the code belongs in code, not documentation.
* **Practice, grouped by what each check rejects:**
  * **Formatting & linting:** Run strict formatters and linters, and write **prescriptive lint error messages** that explain the root cause and exact replacement—testing every custom rule with positive and negative fixtures. Lint auxiliary artifacts too (Markdown docs/skills, Dockerfiles, config schemas).
  * **Types & compilation:** Use strict static type systems and compilers to eliminate entire bug classes upfront.
  * **Boundaries:** Enforce both **internal module boundaries** and **external dependency boundaries**, so pure core modules cannot import I/O or UI libraries and layers cannot reach across the composition root.
  * **Shape & size:** Cap file, function, and test-file length, control-flow nesting, and public methods per class, and reject grab-bag modules (`utils`, `helpers`, `common`, `misc`) so code cannot drift into monoliths.
  * **Dead code & duplication:** Detect unused code and duplicated blocks before agents copy them further.
  * **Comments & escape hatches:** Minimize or ban explanatory code comments where agents use them as "permission slips" to justify hacks, and ban bare-string workarounds. Disallow type-system escapes (`Any`, unchecked casts, non-null assertions, monkey-patching) and casual inline linter/type-checker suppressions.
  * **Shim quarantine:** Allow those escapes only inside a **quarantined shim boundary** with a concrete reason and a lockfile-checked retirement trigger or review deadline for each shim.
  * **Performance & telemetry anti-patterns:** Ban blocking I/O in async code, unstructured log string interpolation, high-cardinality metric labels, and eager heavy imports on startup paths.
  * **Supply chain & history:** Require human approval for new dependencies, locked installs, release cooldowns, pinned tool/image/hook revisions, vulnerability audits, secret scanning, and SBOM/image checks. Enforce **Conventional Commits** via commit-msg hooks and CI so git history stays machine-readable for automated releases and clean reverts.
* **Why it scales:** Costs zero inference tokens, never drifts across model generations, and applies uniformly to every agent and human contributor.

### 3. Automated Verification — *Evidence under stated assumptions*

* **Principle:** Shift from enumerating individual examples ("flipping over stones one by one") to verifying **invariants**—rules that must always hold. No technique gives absolute certainty; each builds stronger **evidence under explicit assumptions** (chosen examples, input generators, modeled state bounds, or spec-to-code alignment).
* **The Verification Escalation Ladder**, ordered from fastest to slowest. Climb only as far as the [blast radius](#5-match-verification-cost-to-blast-radius) warrants:

| Level | Concept | What it catches | Strength | Limitation | Typical tier | Example Tools |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **3a. Example Tests** | Assert chosen inputs and outputs for units and integrations, including a regression test for every fix | Logic errors on known cases, regressions, broken wiring between modules | Fastest executable feedback; documents intent; runs on every edit | Covers only cases someone thought of; agents can write hollow assertions or over-mock | 1 | `pytest`, `Vitest`, ASGI in-process clients, `testcontainers` |
| **3b. Property & Stateful Testing** | State invariants and generate/shrink thousands of inputs or state sequences | Combinatorial edge cases across parsers, serializers, migrations, and UI sequences | Runs in the native language; uncovers edge cases for TDD | **Sampling only**—not proof; generators can be narrowed until they find nothing | 1–2 | `Hypothesis` (`@given`, `RuleBasedStateMachine`), `fast-check`, `Bombadil` |
| **3c. Live Runtime** | Boot the **real built artifact** against real dependencies (live TCP/stdio/PTY/real browser/containers), drive feature-map journeys + live chaos checks, measure perf/OTel redaction, and emit a provenance-stamped proof bundle | Broken user flows, packaging/wiring failures, visual/DOM/console/network/PTY regressions, migration/DB mismatches, concurrency/perf regressions, telemetry/secret leaks | Direct proof of real shipped behavior; portable checks stay mandatory everywhere, environment-specific checks (simulators, paid providers) run under opt-in profiles instead of silent skips, and diff-routed descriptive scenarios guide interactive dogfooding with whatever tools the environment offers | Non-exhaustive; misses rare input/state combinations | 2 | Feature map, live driver CLI, **Playwright & Chromium CDP** (web), `tmux` PTY sessions (CLI/TUI), iOS/Android simulators, Textual `Pilot` + SVGs, OTel OTLP / `InMemorySpanExporter`, sampling profilers |
| **3d. Mutation Testing** | Mutate core domain code and require the test suite to notice—testing the tests rather than the code | Weak or hollow agent assertions, untested branches | Ratcheted mutation scores expose tests that pass without checking anything | Slow and noisy outside pure core logic; equivalent mutants need human triage; cannot replace anti-gaming checks | 3 | `mutmut`, `Stryker` |
| **3e. Model Checking *(opt-in)*** | Model discrete actions & explore the bounded reachable state graph (BFS) | Concurrency bugs, race conditions, sync/notification protocol flaws | Exhaustive within modeled state & depth bounds—no guessing sample counts | **Spec-to-code drift**. A manifest flags changes. Trace conformance checks observed executions within the bounds. | 3 | `TLA+` / TLC, `Quint`, `everystate` |
| **3f. Formal Proofs *(opt-in)*** | Mathematically prove an algorithm or spec satisfies formal laws over its domain | Subtle algorithmic edge cases in tiny, critical cores | Strongest proof over modeled assumptions; proof-carrying compilers reduce spec-to-code drift | Heavyweight toolchain, proof/compile overhead; proofs of external models still require code correspondence | 3 | `Lean`, `Z3`, `Bend` |

Agents can game every rung of this ladder. The defenses live in [Guardrail Integrity](#guardrail-integrity--keep-every-check-honest), not in the rungs themselves.

### 4. Prose & Skills — *Thin, opt-in judgment*

* **Principle:** Natural-language rules (`AGENTS.md`, skills, prompts) are the weakest and costliest guardrail: descriptions consume context every session, agents can rationalize around text, and rules rot as models evolve.
* **Practice:**
  * Reserve prose for what Layers 1–3 cannot express: **definition of done**, **protected files**, **permitted capabilities & escalation conditions**, handling **untrusted inputs**, **intent alignment** (*"restate my goal in your own words"*), a **verification map**, and timeless engineering principles.
  * Avoid overfitting prose into a growing list of past bug notes.
  * Keep skills **opt-in** to protect context from bloat and cross-skill interference; evaluate always-on skills with cross-family LLM judges and prune them as models absorb those capabilities.

### 5. Human Review — *Intent, taste, and risk-scaled diff review*

* **Principle:** Human engineering attention is the scarcest, most expensive resource in the system—spend it where risk and judgment actually live.
* **Practice:**
  * For routine low-risk changes backed by strong Layers 1–3, review **verification artifacts** (Playwright traces & browser screenshots, `tmux` PTY captures, SVG diffs, state diagrams, profiler flamegraphs, span snapshots) rather than syntax.
  * **Diff review is never zero for high-risk surfaces:** mandate human diff review on authentication/authorization, billing, DB migrations, dependencies, concurrency, destructive operations, agent permissions, and CI/guardrail policy.
  * Maintain product discipline: ship behind **feature flags**, **dogfood** aggressively, **unship** ruthlessly, and measure **real quality KPIs** (escaped defects, change failure rate, rollback frequency, flaky-test rate, first-pass green rate, suppression-count trend)—never commit-label ratios that agents can game.

---

## Guardrail Integrity — *Keep every check honest*

* **Principle:** Layers 2 and 3 produce verdicts; integrity makes those verdicts trustworthy. An agent under pressure to turn a check green will take the cheapest path, and the cheapest path is often weakening the check rather than fixing the code. Agents can game weak checks by deleting tests, narrowing generators, adding skips/`xfail`, approving snapshots, over-mocking, faking local screenshots, scraping source files instead of testing behavior, editing thresholds, or adding a shadow tool config.
* **Practice:**
  * **Keep the rubric visible at PR merge time:** Protect guardrail policy (`slop-guard.toml`, `waivers.toml`), CI workflows, gate scripts, shims, and verification manifests with `.github/CODEOWNERS` and branch protection rather than interactive local CLI approvals. When `--base` is supplied, report semantic policy weakenings (raised caps, disabled rules, expanded exclusions, added waivers, lowered test/mutation floors, weakened shim triggers or manifests) as prominent notices so reviewers see them immediately at merge time without blocking routine local iteration. Reject shadow tool configurations outside a trusted allowlist.
  * **Ratchet against the base:** Compare structural debt with the merge base so legacy debt may stay flat or shrink while new violations and metric regressions fail immediately. Never grandfather parse errors, symlinks, shadow configs, embedded git directories, tracked gitignored files, test-collection tampering, expired shims, or expired waivers.
  * **Detect test tampering statically (best effort):** Block unapproved skips and expected failures, test-collection and execution controls, tests that read production source text, production code that detects the test runner, and snapshot-update mode. Require regression tests for bug fixes to fail on the base implementation.
  * **Gate the evidence (the backstop):** Static detection can be evaded, so check the reports themselves. Require fresh JUnit reports with zero skips, reconciled counts, and executed-test floors; mutation reports that count every mutant in the denominator; and model-conformance reports that hash every covered file against a protected manifest. Produce reports outside the checkout in an isolated job.
  * **Re-run independently:** Agents run the reusable live driver locally to prove their work, and CI re-runs the exact same driver—stamping proof bundles (`summary.md`, `report.json`, traces, visual/PTY captures, profiles) with exact commit SHA, toolchain, and lockfile provenance.
  * **Expire every exception:** Waivers carry expiry dates, and shims carry a lockfile version or review deadline after which they block.
  * **Isolate the judge:** Run the guard from a pinned revision outside the target repository's dependency graph, so the diff under review cannot alter the scanner judging it.
  * **Write independent acceptance tests** for high-risk invariants, plus negative authorization and adversarial tests.
* **Limit:** Integrity raises the cost of gaming; it does not stop deliberate forgery. A report can claim a run that never happened, and a PR can propose weaker policy. Layer 5 diff review (`CODEOWNERS` + branch protection + weakening notices) therefore stays mandatory for guardrail policy and CI workflows.

---

## Operating Rules

### 1. The agent cannot quietly weaken its own rubric

* Apply [Guardrail Integrity](#guardrail-integrity--keep-every-check-honest) to every check that gates a merge: shadow-config bans, differential ratcheting, semantic weakening notices, and PR-boundary owner approval (`CODEOWNERS` + branch protection) to weaken any check.
* Execute untrusted agent runs in **disposable isolated runners** with restricted egress and no production credentials. Never mount the host Docker socket into an untrusted agent container (root-equivalent on the host).

### 2. Push every failure *up* the pyramid

When an agent makes a mistake, walk upward before touching prose:

1. Can we make this impossible by design/API/structure? → **Layer 1**
2. Can a type, boundary check, or prescriptive lint rule reject it at zero token cost? → **Layer 2**
3. Can an example test, property test, runtime check, mutation gate, or opt-in formal check catch it? → **Layer 3**
4. Only if judgment is truly required → add a concise principle in prose → **Layer 4**

When an agent games a check instead, the fix belongs in [Guardrail Integrity](#guardrail-integrity--keep-every-check-honest), and the bypass becomes a permanent negative fixture.

### 3. Graduate trust before automating the Outer Loop

* **Inner Loop (Trust & Quality):**
  `Clarify Intent → Write Code → Static Checks (L1/L2) → Automated Verification (L3) → Iterate until green`
* **Graduated Rollout Ladder (never jump straight to blind auto-merge):**
  `Draft PR → Independently verified PR → Human-approved merge → Restricted low-risk auto-merge (explicit exclusion list) → Canary → Monitored rollout`
* **Outer Loop Safety:** Authenticate every trigger (never let untrusted issue webhooks directly drive write-privileged agents), enforce trigger deduplication, concurrency/token budgets, audit trails, rollback criteria, flag expiry, and a kill switch. Remember: feature flags cannot undo corrupted data, leaked secrets, or external side effects.
* **Exit criteria for raising autonomy:** Track measurable Inner Loop metrics—high first-pass green rate, low revert/change-failure rate, zero unapproved suppression growth, and low flaky-test rate.

### 4. Slice performance & observability across the pyramid

* **Layer 1 (Architecture):** Fast paths by construction + vendor-neutral OTLP traces/metrics/wide events + centralized PII/secret redaction.
* **Layer 2 (Static):** Ban perf and telemetry anti-patterns at zero runtime cost (blocking async calls, eager heavy imports, unstructured log interpolation, high-cardinality metric labels).
* **Layer 3c (Live Runtime — primary home):** Deterministic proxy perf gates (query counts, import budgets, bundle budgets, controlled memory checks) + in-memory OTel span/log & canary secret-redaction assertions in PR CI; statistical benchmarks and sampling-profiler flamegraphs on dedicated runners / optimization loops in Tier 3.
* **Outer Loop:** Production OTLP telemetry watches live p95 latency, startup time, error rates, and memory growth, feeding regressions back into Layer 2/3.
* **Not Layer 4:** Writing *"make it fast"* or *"log properly"* in prose does nothing—prose only points agents to the benchmark/profiling and telemetry commands.

### 5. Match verification cost to blast radius

* **Standard UI & glue code:** Strict types + linters + example tests + live runtime / smoke checks (3a, 3c).
* **Any invariant over structured inputs or state transitions** (parsers, serializers, transforms, UI flows, migrations—whether 10 cases or 10,000): Add **property / stateful testing** (3b) right away.
* **Critical business/domain logic where hollow agent tests are risky:** Add **scoped, ratcheted mutation testing** (3d, nightly or on touched domain functions).
* **High-stakes concurrent/distributed protocols or tiny core algorithms:** Escalate to **opt-in, human-approved model checking (3e) or formal proofs (3f)** with explicit spec-to-code sync tracking. For state machines, [replay model transitions through the real implementation](./README.md#model-conformance), check independently generated traces and require known faulty variants to fail. Record the model bounds and any assumptions about external systems.

---

## Where `slop-guard` Fits

The [adoption guide](ADOPTION.md) and [machine-readable catalogue](src/slop_guard/adoption/blueprint.toml) map the entire blueprint to project work. Use `guard assess` to start, then `guard next` to inspect the next task and its acceptance and rejection cases.

This blueprint is tool-agnostic. `slop-guard` implements two parts of it:

* **Guardrail Integrity**, in full: shadow-config bans, semantic policy-weakening notices, the differential ratchet, static test-tampering detection, JUnit/mutation/conformance evidence gates, waiver and shim expiry, and workspace hygiene—run from a pinned revision outside the target's dependency graph, with human sign-off once at PR merge time via `CODEOWNERS`.
* **The custom Layer 2 rules off-the-shelf linters miss:** shape and size limits, domain purity, comment and escape-hatch bans, shim quarantine, duplication, and optional React footguns.

**Keep the project's tool choices.** In every language, start with the owner's explicit choices and the project's existing checks. Offer an opinionated default only for an uncovered role. Test that the chosen check rejects a real defect in the intended scope. When two tools compete for the same job, surface the choice before adding either.

The project's own tools run everything else—formatters, linters, type checkers, test runners, live drivers, model checkers, and provers. `slop-guard` checks that those tools cannot be quietly weakened and gates the evidence they produce. See [What `slop-guard` checks](./README.md#what-slop-guard-checks) for the rule map.

---

## Reference Sources

* Lauren Tan (`@poteto`) — [All Code Is Slop (Except Mine)](https://youtu.be/O_zcc6Xl12g) (AI Engineer Code Summit)
* Lauren Tan & Matt Palmer — [Why AI Agents Are Turning Into Bots](https://youtu.be/wyM8cSv85hk) (Latent Space)
* Lauren Tan & Matt Palmer — [Software factories, the future of engineering, and mindset](https://youtu.be/7_kbBlaCQ9k)
* Warp — [Formal verification for coding agents: a complete guide](https://www.youtube.com/watch?v=V549brOY5ow&t=1916s)
