# High-Trust Agentic Engineering — Concept Blueprint

A conceptual framework for shipping high volumes of agent-authored code without sacrificing quality, performance, security, or product coherence.

Core thesis: **Don't automate a low-trust loop—and never let an agent grade its own homework.** Invest first in an environment where agents produce good code by default, prove their own work against protected guardrails, and graduate gradually toward higher autonomy.

---

## The Inverted Trust Pyramid

Prioritize effort from **top to bottom**—moving guardrails out of expensive, probabilistic prose/human review and up into cheap, deterministic enforcement.

```text
  HIGHEST LEVERAGE · CHEAPEST · DETERMINISTIC  (Spend most effort here)
  ┌──────────────────────────────────────────────────────────────────────┐
  │ 1. ARCHITECTURE & CODEBASE   "Make good code the path of least       │
  │                               resistance."                           │
  ├──────────────────────────────────────────────────────────────────────┤
  │   2. STATIC GUARDRAILS       "Make bad code fail before it runs."    │
  ├──────────────────────────────────────────────────────────────────────┤
  │     3. VERIFICATION          "Make the agent prove it works."        │
  │        a) Runtime / Behavioral   b) Property & Mutation Testing      │
  │        c) Model Checking (opt-in) d) Formal Proofs (opt-in)          │
  ├──────────────────────────────────────────────────────────────────────┤
  │       4. PROSE & SKILLS      "Guide judgment—sparingly."             │
  ├──────────────────────────────────────────────────────────────────────┤
  │         5. HUMAN REVIEW      "Judge intent, taste & high-risk diffs."│
  └──────────────────────────────────────────────────────────────────────┘
  LOWEST LEVERAGE · MOST EXPENSIVE · PROBABILISTIC  (Minimize time here)
```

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

* **Principle:** Any constraint a machine can verify deterministically belongs in code, not documentation.
* **Practice:**
  * Use strict static type systems and compilers to eliminate entire bug classes upfront.
  * Enforce both **internal module boundaries** and **external dependency boundaries** (so pure core modules cannot import I/O or UI libraries), plus **duplication and dead-code detection**.
  * Write **prescriptive lint error messages** that explain the root cause and exact replacement—and test every custom rule with positive and negative fixtures.
  * Minimize or ban explanatory code comments where agents use them as "permission slips" to justify hacks, ban bare-string workarounds, and disallow casual inline linter/type-checker suppressions outside a **quarantined shim boundary** with a shrinking, human-owned budget and lockfile-checked retirement triggers.
  * Ban known **performance and telemetry anti-patterns** statically (blocking I/O in async code, unstructured log string interpolation, high-cardinality metric labels, eager heavy imports on startup paths).
  * Enforce **supply-chain hygiene**: human approval for new dependencies, locked installs, release cooldowns, pinned tool/image/hook revisions, vulnerability audits, secret scanning, and SBOM/image checks.
  * Enforce **Conventional Commits** via commit-msg hooks and CI so git history stays machine-readable for automated releases and clean reverts.
  * Lint auxiliary artifacts deterministically too (Markdown docs/skills, Dockerfiles, config schemas).
* **Why it scales:** Costs zero inference tokens, never drifts across model generations, and applies uniformly to every agent and human contributor.

### 3. Automated Verification — *Evidence under stated assumptions*

* **Principle:** Shift from enumerating individual examples ("flipping over stones one by one") to verifying **invariants**—rules that must always hold. No technique gives absolute certainty; each builds stronger **evidence under explicit assumptions** (input generators, modeled state bounds, or spec-to-code alignment).
* **Anti–test-gaming defenses:** Agents can game weak checks by deleting tests, narrowing generators, adding skips/`xfail`, approving snapshots, over-mocking, faking local screenshots, or scraping source files instead of testing behavior. Defend with:
  * Regression tests for bug fixes proven to fail on the base implementation.
  * CI rules blocking unapproved test deletions, skips, `xfail` additions, lowered thresholds, or snapshot-update mode, with JUnit report and mutation gates backing up best-effort static detection.
  * Independent acceptance tests for high-risk invariants and negative authorization/adversarial tests.
  * **Independent live verification in CI:** Agents run the reusable live driver locally against the built artifact to prove their work, and CI re-runs the exact same driver independently—stamping proof bundles (`summary.md`, `report.json`, traces, visual/PTY captures, profiles) with exact commit SHA, toolchain, and lockfile provenance.
* **The Verification Escalation Ladder:**

| Level | Concept | What it catches | Strength | Limitation | Example Tools |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **3a. Runtime / Behavioral** | Boot the **real built artifact** against real dependencies (live TCP/stdio/PTY/real browser/containers), drive feature-map journeys + live chaos checks, measure perf/OTel redaction, and emit a provenance-stamped proof bundle | Broken user flows, packaging/wiring failures, visual/DOM/console/network/PTY regressions, migration/DB mismatches, concurrency/perf regressions, telemetry/secret leaks | Direct proof of real shipped behavior; reusable live driver cuts token waste and prevents zombie processes; Playwright/CDP proves real browser rendering, console/network cleanliness, and traces; deterministic proxy perf gates avoid wall-clock CI flake; humans review proof artifacts instead of diffs | Non-exhaustive; misses rare input/state combinations | Feature map, live driver CLI, **Playwright & Chromium CDP** (web), `tmux` PTY sessions (CLI/TUI), Textual `Pilot` + SVGs, `testcontainers`, OTel OTLP / `InMemorySpanExporter`, sampling profilers |
| **3b. Property & Mutation Testing** | State invariants and generate/shrink thousands of inputs/state sequences; mutate core domain code to audit test strength | Combinatorial edge cases across parsers, serializers, migrations, UI sequences—and weak/hollow agent assertions | Runs in native language; property tests uncover edge cases for TDD while ratcheted mutation scores expose untested branches | **Sampling only** for properties; mutation testing is slow/noisy outside pure core logic and cannot replace anti-gaming checks | `fast-check`, `Hypothesis` (`@given`, `RuleBasedStateMachine`), `Bombadil`, `mutmut` |
| **3c. Model Checking *(opt-in)*** | Model discrete actions & explore the bounded reachable state graph (BFS) | Concurrency bugs, race conditions, sync/notification protocol flaws | Exhaustive within modeled state & depth bounds—no guessing sample counts | **Spec-to-code drift**. A manifest flags changes. Trace conformance checks observed executions within the bounds. | `TLA+`, `Quint`, `everystate` |
| **3d. Formal Proofs *(opt-in)*** | Mathematically prove an algorithm or spec satisfies formal laws over its domain | Subtle algorithmic edge cases in tiny, critical cores | Strongest proof over modeled assumptions; proof-carrying compilers reduce spec-to-code drift | Heavyweight toolchain, proof/compile overhead; proofs of external models still require code correspondence | `Lean`, `Z3`, `Bend` |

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

## Operating Rules

### 1. The agent cannot edit its own rubric (Guardrail Integrity)

* Protect CI workflows, lint/type/boundary configs, guardrail tests, coverage/mutation thresholds, snapshot baselines, dependency sources, and release permissions via CODEOWNERS / protected paths; require human approval to weaken any check.
* In CI, read lint/guardrail policy from the **base commit**, block policy changes by default, and let head policy changes take effect only with an owner's approval record that is committed with the change and tied to the exact protected files reviewed.
* Execute untrusted agent runs in **disposable isolated runners** with restricted egress and no production credentials. Never mount the host Docker socket into an untrusted agent container (root-equivalent on the host).

### 2. Push every failure *up* the pyramid

When an agent makes a mistake, walk upward before touching prose:

1. Can we make this impossible by design/API/structure? → **Layer 1**
2. Can a type, boundary check, or prescriptive lint rule reject it at zero token cost? → **Layer 2**
3. Can a runtime check, property test, mutation gate, or opt-in formal check catch it? → **Layer 3**
4. Only if judgment is truly required → add a concise principle in prose → **Layer 4**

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
* **Layer 3a (Runtime — primary home):** Deterministic proxy perf gates (query counts, import budgets, controlled memory checks) + in-memory OTel span/log & canary secret-redaction assertions in PR CI; statistical benchmarks and sampling-profiler flamegraphs on dedicated runners / optimization loops.
* **Outer Loop:** Production OTLP telemetry watches live p95 latency, startup time, error rates, and memory growth, feeding regressions back into Layer 2/3.
* **Not Layer 4:** Writing *"make it fast"* or *"log properly"* in prose does nothing—prose only points agents to the benchmark/profiling and telemetry commands.

### 5. Match verification cost to blast radius

* **Standard UI & glue code:** Strict types + linters + runtime verification / smoke checks.
* **Any invariant over structured inputs or state transitions** (parsers, serializers, transforms, UI flows, migrations—whether 10 cases or 10,000): Add **property / stateful testing** right away.
* **Critical business/domain logic where hollow agent tests are risky:** Add **scoped, ratcheted mutation testing** (nightly or on touched domain functions).
* **High-stakes concurrent/distributed protocols or tiny core algorithms:** Escalate to **opt-in, human-approved model checking (3c) or formal proofs (3d)** with explicit spec-to-code sync tracking. For state machines, [replay model transitions through the real implementation](./README.md#model-conformance), check independently generated traces and require known faulty variants to fail. Record the model bounds and any assumptions about external systems.

---

## Reference Sources

* Lauren Tan (`@poteto`) — [All Code Is Slop (Except Mine)](https://youtu.be/O_zcc6Xl12g) (AI Engineer Code Summit)
* Lauren Tan & Matt Palmer — [Why AI Agents Are Turning Into Bots](https://youtu.be/wyM8cSv85hk) (Latent Space)
* Lauren Tan & Matt Palmer — [Software factories, the future of engineering, and mindset](https://youtu.be/7_kbBlaCQ9k)
* Warp — [Formal verification for coding agents: a complete guide](https://www.youtube.com/watch?v=V549brOY5ow&t=1916s)
