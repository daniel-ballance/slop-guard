# Autonomous Issue & PR Review Pipeline (v2)

The authoritative outer-loop delivery and review architecture for repositories guarded by `slop-guard`. It extends the [High-Trust Agentic Engineering blueprint](./CONCEPT.md) and [change verification model](./VERIFICATION.md) into **Pipeline v2**: a mobile-first, intent-enforced autonomous issue-to-PR system driven by native tracker events and a deterministic state-reconciler.

> **Slop Guard is the steel cage around the china shop; concise prose civilizes the bull; the maintainer's intent is explicitly captured, frozen, and enforced.**

This document defines **Part 1 — the tool-agnostic Pipeline v2 architecture and invariants** so any issue tracker, CI system, and agent orchestrator can implement it.

- **Part 2 (T3 Code + GitHub Reference Implementation):** [`pipelines/t3-github/README.md`](./pipelines/t3-github/README.md) ([webhooks](./pipelines/t3-github/webhooks.md), [reconciler & templates](./pipelines/t3-github/reconciler.md)).
- **Planned CLI Tooling Spec (`intent lint`, `intent check`, `pipeline doctor`):** [`pipelines/ROADMAP.md`](./pipelines/ROADMAP.md).
- **GitHub App Persona Helpers:** `tools/github-bots/` (`gh-bot-setup`, `gh-bot-token`, `bots.example.json`).

---

## Core Invariants

Every implementation of Pipeline v2 must preserve eight non-negotiable invariants. The first four define the v2 intent and control-plane boundary; the remaining four preserve v1's verification and containment guarantees.

1. **Only an authenticated human action authorizes work:** Prose comments refine intent; they never authorize builds or merges. Only an explicit, authenticated maintainer action (`go`) authorizes implementation, and only a human maintainer merges.
2. **The builder never writes or edits its own exam:** An independent, read-only reviewer persona drafts both the **Intent Contract** and the final **PR Intent Proof Card**. The builder reads **only the frozen contract**—never raw public issue text—preventing both intent drift and prompt injection.
3. **Events are doorbells; tracker state is truth:** Webhooks never carry authoritative workflow state. Every webhook wakes a deterministic **state-reconciler** that fetches canonical tracker state and emits a single idempotent action or `noop`. A daily reconciliation sweep catches dropped or failed webhook deliveries.
4. **One active agent PR per repository:** Limiting each repository to a single active agent PR bounds maintainer review load and eliminates rebase-conflict storms on shared configuration and registry files.
5. **Guardrail integrity stays immutable:** The differential ratchet (`--base`), structural budgets, banned-API rules, test/coverage/conformance evidence, and policy-weakening detection remain enforced throughout. Any `Policy weakened` notice blocks unless explicitly approved via `CODEOWNERS` at PR merge time.
6. **Always open as Draft; never auto-merge:** Automation creates Draft PRs only. A PR flips from Draft to Ready only after CI is green on the current head SHA and the independent review panel approves it. Final merge always belongs to a human maintainer.
7. **Gate multi-model PR review behind green CI and keep reviewers strictly read-only:** Never burn cross-model review cycles on failing builds. Post-PR reviewers run read-only (`contents: read`), submit native `APPROVE` or `REQUEST_CHANGES` reviews, and file out-of-scope findings—they never commit, push, merge, or close PRs.
8. **Bound every automated loop and prevent recursion:** Cap automated fixes at **3 rounds since the maintainer's last action** across a unified fix queue (red CI, `CHANGES_REQUESTED` reviews, and failed-without-push builder attempts) before escalating to the maintainer. File out-of-scope findings atomically with `bot-found` so they never self-trigger, and auto-settle agent sessions on every clean terminal exit.

---

## Five Tool-Agnostic Signals

Pipeline v2 replaces polling loops, long-lived PR watcher threads, and verdict-label choreography with **five tracker signals** feeding one deterministic state-reconciler:

```text
  [1. Intent Changed]        [2. Intent Authorized]         [5. Slot Free]
   (issue open/edit or        (maintainer applies            (agent/* PR merged
    maintainer comment)        or removes `go`)               or closed unmerged)
            │                          │                              │
            ▼                          ▼                              ▼
  ┌───────────────────────────────────────────────────────────────────────────┐
  │                 DETERMINISTIC STATE-RECONCILER                            │
  │  Reads canonical tracker state ──► emits ONE action or `noop`             │
  │  (Also invoked by daily sweep to heal dropped/failed webhook deliveries)  │
  └──────┬──────────────────────┬───────────────────────┬─────────────────────┘
         │                      │                       │
         ▼                      ▼                       ▼
  [Reviewer Persona]     [Builder Persona]      [Slot Management]
   Draft/revise           If 1-PR slot free:     Merged  ──► start next `go`
   Intent Contract vN     build from frozen      Closed  ──► strip `go`
   Assign to maintainer   contract only ──►
                          Open Draft PR
                                │
                                ▼
  [3. Evidence Ready] (CI workflow completed on `agent/*`)
     ├─ CI Red   ──► Reviewer submits `REQUEST_CHANGES` (unified fix queue)
     └─ CI Green ──► Rebase cache hit (`patch-id --verbatim` + contract hash)?
                       ├─ Yes ──► Reuse sign-off ──► Builder marks Ready
                       └─ No  ──► Blind Readback + Review Panel
                                    ├─ Blockers ──► `REQUEST_CHANGES`
                                    └─ Clean    ──► `APPROVE` + Intent Proof Card
                                                    + request maintainer review
                                                    ──► Builder marks Ready
                                │
                                ▼
  [4. Changes Requested] (Reviewer persona OR maintainer `CHANGES_REQUESTED`)
     ├─ Rounds since maintainer's last action < 3 ──► Wake Builder on same PR
     └─ Rounds >= 3 ──► Escalate to maintainer (no auto-settle)
```

| Signal | Canonical Trigger | Reconciler Action |
| :--- | :--- | :--- |
| **1. Intent changed** | Issue opened/edited or maintainer comments on issue (not `no-agent` / `bot-found` on initial open) | Read-only reviewer drafts or revises Intent Contract (`vN+1`) and assigns issue to maintainer. |
| **2. Intent authorized** | Maintainer applies `go` (or removes `go` to revoke) | If `go` applied and no active `agent/*` PR exists, launch builder from the frozen contract; if a PR is already active, leave queued. If `go` removed, halt at next checkpoint. |
| **3. Evidence ready** | CI workflow completes on an `agent/*` PR head SHA | **Green:** check rebase-aware review cache; if uncached, run Blind Readback + Review Panel. **Red:** submit `REQUEST_CHANGES` (state: `CHANGES_REQUESTED`) into the unified fix queue (within the 3-round cap, else escalate). |
| **4. Changes requested** | Native `CHANGES_REQUESTED` review from reviewer persona or maintainer | If rounds since maintainer's last action `< 3`, wake builder on the same PR to fix, re-verify, and push. At `>= 3`, escalate to maintainer. |
| **5. Slot free** | Active `agent/*` PR is closed | **Merged:** start the next queued `go` issue (oldest eligible first). **Closed unmerged:** strip `go` so the rejected build does not automatically restart. |

---

## The Intent Contract (`<=90` Words)

Before any code is written, an independent read-only reviewer translates the issue into a concise, mobile-scannable **Intent Contract** posted on the issue:

````markdown
### Intent Contract

**You said**
> "<verbatim quote of the maintainer's core ask>"

**Will do**
- **A1.** <concrete, verifiable outcome>
- **A2.** <concrete, verifiable outcome>

**Won't do**
- <explicit non-goal or boundary>

**I'm assuming**
- <smart default accepted automatically when `go` is applied>

Reply to adjust, or add **`go`** to build.

<details>
<summary>Machine metadata</summary>

```yaml
contract_version: 1
issue: 53
touches:
  - PIPELINE.md
  - pipelines/**
  - tools/github-bots/**
  - tests/test_github_bots*.py
forbid:
  - .github/workflows/**
  - src/slop_guard/**
outcomes: [A1, A2]
source_sha256: "<sha256 of canonical issue title/body + maintainer comments>"
```

</details>
<!-- intent-contract:v1 issue=53 -->
````

Contract lifecycle rules:

- **Mobile-first brevity:** Keep the visible prose at **`<=90` words** and **`A1..A5`** concrete outcomes. Capture sensible defaults under `I'm assuming` so the maintainer can approve with a single `go` tap instead of typing answers on mobile.
- **Canonical content hashes (`source_sha256` & `contract_sha256`):**
  - `source_sha256` is the lowercase hex SHA-256 of the canonical UTF-8 JSON object (sorted keys, compact separators, LF-normalized strings) `{"title": issue.title, "body": issue.body, "maintainer_comments": [{"id": c.id, "updated_at": c.updated_at, "body": c.body}, ...]}` ordered by ascending `id` for comments authored by the maintainer (excluding bot comments).
  - `contract_sha256` is the lowercase hex SHA-256 of the UTF-8, LF-normalized (`\r\n` → `\n`, trailing whitespace trimmed) full comment body of the frozen `<!-- intent-contract:vN issue=M -->` Intent Contract.
- **Frozen boundary:** Once `go` is applied, the builder receives **only the frozen Intent Contract** (and repository code/docs)—never raw public issue text or third-party comments.
- **Edits and revisions invalidate authorization:** Any issue title/body edit or maintainer comment that changes `source_sha256` (even if an `agent/*` PR is already open, or if an `issues.edited` webhook was dropped) triggers Signal 1 or the reconciler/sweep to draft `vN+1`, clears stale `go`, pauses automated PR transitions, and requires a fresh `go` (contract `updated_at` must precede `go` authorization and `source_sha256` must match live issue state). Removing `go` revokes build authorization at the next checkpoint.

---

## Intent Enforcement ("Slop Guard for Intent")

Pipeline v2 pairs deterministic mechanical checks with an adversarial semantic check so neither scope creep nor subtle behavioral drift survives review.

### Deterministic Intent Checks (Planned Tooling)

Deterministic enforcement extends Slop Guard's verification engine without adding merge hotspots:

- **`slop-guard intent lint`:** Checks contract word budget (`<=90` words), outcome/assumption caps, required sections, and valid machine metadata before freezing.
- **`slop-guard intent check`:** Verifies changed files stay within `touches`, never hit `forbid`, flags unapproved new dependencies/CLI flags/public APIs, checks `contract.updated_at < go`, verifies `source_sha256` against canonical issue title/body + maintainer comments, and flags unabsorbed maintainer edits or comments.
- **Conflict-free proof artifacts:** Per-issue proof files (`verification/intent/<N>.toml`) and flow-split feature maps eliminate hotspot merge conflicts on `pyproject.toml` and `verification/feature_map.yaml`.
- **Outcome proofs via `regressions` gate:** New outcomes (`A1..A5`) must fail on the base revision and pass on the candidate; must-not-change invariants must pass on both.

These CLI subcommands are specified in [`pipelines/ROADMAP.md`](./pipelines/ROADMAP.md) and tracked as follow-up implementation work.

### Semantic Verification: Blind Readback & Intent Proof Card

Deterministic tests prove *what passes*, not whether the diff matches what the maintainer actually meant. Post-CI review closes that gap with **Blind Readback**:

1. **Blind Readback Reviewer (fresh context, read-only):** Reads **only the git diff**—never the builder's PR title, PR description, commit messages, or Intent Contract—and writes **3 plain-language lines** describing what the diff actually changes.
2. **Parallel Code Audit (fresh contexts, read-only):** Independent reviewers audit architecture, security, guardrail/policy compliance, edge cases, and regression/negative test rigor with exact `path:line` citations.
3. **Judge Synthesis:** Compares the Blind Readback against `You said` and the frozen Intent Contract (`Will do` / `Won't do`), verifies every cited finding directly against the checked-out code, drops false positives and minor nits, and emits either:
   - **`REQUEST_CHANGES` (review state `CHANGES_REQUESTED`):** Inline blocker findings on the PR.
   - **`APPROVE` + 6-Line Intent Proof Card:** Concise mobile-scannable summary posted directly on the PR (`Blind readback`, `Contract coverage A1..An`, `Policy & CI`, `Follow-ups filed`) with a machine-readable footer persisting the full cache key.

### Rebase-Aware Review Caching

Clean rebases onto an updated `main` change commit SHAs without changing patch semantics. Key the panel's approval record on `(git patch-id --verbatim, contract_sha256)`—**never** `git patch-id --stable`, which strips whitespace including Python indentation and string-literal spaces—where `contract_sha256` is the SHA-256 of the canonical LF-normalized frozen Intent Contract comment body:

- Persist the full `patch_id` and full `contract_sha256` in a machine-readable footer on the `APPROVE` review so stateless runs can match it exactly.
- If a PR is rebased cleanly onto `main` (verified clean rebase with no patch alterations) and CI finishes green on the new head SHA with an identical `(patch_id, contract_sha256)` matching a prior `APPROVE` (including one automatically `DISMISSED` by stale-approval protection, never one manually dismissed by the maintainer or superseded by `CHANGES_REQUESTED`), post a fresh lightweight `APPROVE` on the new head SHA instead of burning a redundant multi-model review pass.
- Any code or whitespace edit, conflict resolution that alters the patch, or contract revision changes the key and triggers a fresh Blind Readback + Review Panel.

---

## Role Separation & Least-Privilege Personas

Separate identity and API permissions across three bot personas—never run automation under the human maintainer's personal credentials:

| Persona | Code Access | Tracker / PR Access | Responsibility & Security Boundary |
| :--- | :--- | :--- | :--- |
| **`reporter`** | None | Issues write only | Files user-dictated issues (e.g., from mobile voice capture) and agent-discovered `bot-found` bugs. Zero code or PR access. |
| **`reviewer`** | **Read-only** (`contents: read`) | Issues write, PR reviews/comments write, checks/actions read | Drafts Intent Contracts, runs Blind Readback and Review Panel, submits native `APPROVE` / `REQUEST_CHANGES` reviews, requests maintainer review, and files `bot-found` follow-ups. Cannot push code or modify workflows. |
| **`builder`** | Write (`agent/**` only, **no workflows**) | PRs write (**no `issues: write`**), checks/actions read | Implements strictly from the frozen Intent Contract, pushes to `agent/**`, opens Draft PRs, addresses `CHANGES_REQUESTED`, and flips Draft → Ready after panel `APPROVE`. Cannot write to `main`, edit issues/contracts, or modify `.github/workflows/`. |

> **Why `builder` flips Draft → Ready:** On GitHub, `markPullRequestReadyForReview` requires write access beyond `reviewer`'s `contents: read` boundary. Keeping `reviewer` strictly read-only while letting `reviewer` submit `APPROVE` + request maintainer review and having `builder` invoke `pr ready` preserves strict least privilege.

---

## Label Diet & Native Events (`9 -> 3`)

Pipeline v2 trims repository labels from nine down to **three**:

| Label | Applied By | Meaning |
| :--- | :--- | :--- |
| **`go`** | Maintainer only | Explicit human authorization to build the frozen Intent Contract. Removed automatically if the resulting PR is closed unmerged. |
| **`no-agent`** | Maintainer only | Hard opt-out; webhooks and daily sweeps ignore the issue completely. |
| **`bot-found`** | `reviewer` / `reporter` | Applied **atomically inside the issue creation call** for out-of-scope review follow-ups and agent-discovered bugs; suppressed from Signal 1 auto-contracting so follow-ups never self-trigger. |

All six remaining v1 workflow labels are replaced by native tracker state and events:

| Retired v1 Label | Replaced By in Pipeline v2 |
| :--- | :--- |
| `agent:implement` | `go` |
| `follow-up`, `self-reported` | `bot-found` |
| `needs-decision`, `needs-info` | Issue assigned to maintainer (Intent Contract awaiting review/reply) |
| `agent:review` | Native CI completion (`workflow_run.completed` on `agent/*`) |
| `agent:changes-requested` | Native `pull_request_review` (`CHANGES_REQUESTED`) |
| `human:review` | PR marked Ready + native PR review request to maintainer |

---

## Follow-Up Anti-Loop & Session Hygiene

- **Crisp severity bar:** Fix in-scope blockers in the current PR; drop minor style nits; deduplicate genuine out-of-scope issues (pre-existing bugs, LOC-ceiling cleanups, deferred edge cases) against open/closed issues and file them atomically with `bot-found`.
- **Atomic suppression:** Always attach `bot-found` in the `create issue` API call itself—never in a follow-up edit—so the initial `issues.opened` event carries the suppression label.
- **Unified 3-round cap:** Count builder fix iterations across red CI, `CHANGES_REQUESTED` reviews, and failed-without-push builder attempts since the maintainer's last action. At round 3, stop automated retries and escalate to the maintainer with the exact blocker.
- **Auto-settle on every clean exit:** Short-lived webhook and sweep sessions settle automatically on `noop`, contract handoff, PR promotion, and clean builder turns. Only unexpected runtime failures or max-round escalations remain unsettled in the operator's inbox.

---

## Reference Implementation & Roadmap

- **Part 2 — T3 Code + GitHub Reference Guide:** [`pipelines/t3-github/README.md`](./pipelines/t3-github/README.md) covers the 3-label setup, Tailscale MagicDNS mobile onboarding wizard, ambient credential isolation, repository rulesets, Hybrid Mobile Cockpit, cross-model roster, and thin repo-local skills.
  - **Webhooks (5 Signals / 6 T3 Tasks) + Daily Sweep:** [`pipelines/t3-github/webhooks.md`](./pipelines/t3-github/webhooks.md)
  - **Deterministic Reconciler & Templates:** [`pipelines/t3-github/reconciler.md`](./pipelines/t3-github/reconciler.md)
- **Intent & Doctor CLI Roadmap:** [`pipelines/ROADMAP.md`](./pipelines/ROADMAP.md) specifies the planned `slop-guard intent lint`, `slop-guard intent check`, per-issue proof files (`verification/intent/<N>.toml`), flow-split feature maps, and `pipeline doctor` checks.
