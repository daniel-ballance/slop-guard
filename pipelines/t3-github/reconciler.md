# Deterministic State-Reconciler & Templates (Pipeline v2)

In Pipeline v2, webhooks are **doorbells** and tracker state is **truth**. Every webhook run (and the daily sweep) extracts only the target identifier (issue number, PR number, or `head_branch`) from the event, fetches canonical GitHub state via `gh-bot-token`, computes **one idempotent action** (or `noop`), executes it under the least-privilege persona, and auto-settles on clean exit.

---

## 1. Canonical Tracker State Snapshot

Before waking any LLM role, gather the canonical snapshot via read-only GitHub API calls (using `gh-bot-token --gh reviewer` with isolated `GH_CONFIG_DIR`):

- **Open `agent/*` PRs:** `number`, `headRefName`, `headRefOid`, `isDraft`, `state`, `author`, `reviews`, `reviewRequests`, `statusCheckRollup`, linked issue number.
- **Target Issue (or queued `go` issues):** `number`, `state`, `labels`, `assignees`, `updatedAt`, timeline events for `go` (`labeled` / `unlabeled`), maintainer comments, and the latest `<!-- intent-contract:vN issue=M -->` comment authored by `reviewer[bot]`.
- **Rebase Cache Key:** Compute `patch_id` (`git diff origin/main...<head_sha> | git patch-id --stable`) paired with `contract_sha256` from the frozen Intent Contract.
- **Unified Fix Round Count:** Count `builder[bot]` pushes (or `CHANGES_REQUESTED` cycles) on the PR strictly **after** the maintainer's most recent action (`go` label event or human review/comment).

---

## 2. Deterministic State-Transition Table

| Signal / Context | Canonical State Condition | Emitted Action | Acting Persona |
| :--- | :--- | :--- | :--- |
| **Intent changed** | Issue closed, carries `no-agent`, or already has an open `agent/*` PR | `noop` (settle) | — |
| **Intent changed** | Open issue has new/edited maintainer text or comment newer than latest `<!-- intent-contract:vN -->` | Draft or revise Intent Contract `vN+1`; assign `<OWNER_LOGIN>` (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | No fresh contract (`contract.updated_at >= go` or missing) | Draft/refresh contract first; assign `<OWNER_LOGIN>` to confirm (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | Active `agent/*` PR already exists for another issue | Leave queued (`noop`, settle) | — |
| **Intent authorized (`go` added)** | Fresh frozen contract exists AND 1-PR slot is free | Build strictly from frozen contract on `agent/issue-<N>-<slug>`, run local gates, open Draft PR (settle) | `builder[bot]` |
| **Intent authorized (`go` removed)** | `go` stripped while issue is queued or at checkpoint | Halt / do not start or push further automated work (settle) | — |
| **Evidence ready (CI red)** | Required CI check failed on current `headRefOid`, rounds `< 3` | Post native `CHANGES_REQUESTED` review with failing job/log summary (settle) | `reviewer[bot]` |
| **Evidence ready (CI red)** | Required CI check failed on current `headRefOid`, rounds `>= 3` | Escalate to `<OWNER_LOGIN>` with exact blocker (leave unsettled in T3 Inbox) | `reviewer[bot]` |
| **Evidence ready (CI green)** | Required checks still pending or `head_sha != headRefOid` | `noop` (settle) | — |
| **Evidence ready (CI green)** | Matching `(patch_id, contract_sha256)` already approved on this PR | Reuse approval → `builder[bot]` runs `pr ready` if still Draft (settle) | `reviewer[bot]` / `builder[bot]` |
| **Evidence ready (CI green)** | Unreviewed `(patch_id, contract_sha256)` | Run Blind Readback + Parallel Panel + Judge: post `CHANGES_REQUESTED` OR `APPROVE` + Proof Card + `--add-reviewer <OWNER_LOGIN>`, then `builder[bot]` runs `pr ready` (settle) | `reviewer[bot]`, then `builder[bot]` |
| **Changes requested** | Open `agent/*` PR with unaddressed `CHANGES_REQUESTED`, rounds `< 3` | Wake builder on same branch to fix blockers, re-run local gates, push, resolve addressed threads (settle) | `builder[bot]` |
| **Changes requested** | Open `agent/*` PR with `CHANGES_REQUESTED`, rounds `>= 3` | Escalate to `<OWNER_LOGIN>` (leave unsettled in T3 Inbox) | `reviewer[bot]` |
| **Slot free (merged)** | Closed `agent/*` PR has `merged == true` | Select oldest eligible open `go` issue and emit `start_build` (settle) | `builder[bot]` |
| **Slot free (unmerged)** | Closed `agent/*` PR has `merged == false` | Strip `go` from linked issue and post short note (settle) | `reviewer[bot]` |

---

## 3. Role Prompt Boundaries

Enforce strict information boundaries when delegating roles inside a reconciler run:

- **Contract Drafter (`reviewer[bot]`):** Reads issue body, maintainer comments, and repository files read-only. Never writes code or pushes commits. Produces the `<=90`-word Intent Contract plus collapsed YAML metadata.
- **Builder (`builder[bot]`):** Receives **only the frozen Intent Contract** (`<!-- intent-contract:vN issue=M -->`), repository docs (`AGENTS.md`, thin local skill), and—during `CHANGES_REQUESTED` rounds—verified review findings or CI failure logs. **Never receives raw public issue text or untrusted third-party comments.**
- **Blind Readback Reviewer (`reviewer[bot]`, fresh context):** Receives **only** `git diff origin/main...HEAD`. Never receives the PR title, PR body, commit log, issue body, or Intent Contract. Returns exactly 3 plain-language lines describing what the diff actually does.
- **Panel Auditors A & B (`reviewer[bot]`, fresh parallel contexts):** Receive the detached read-only PR checkout (`git fetch origin main pull/<N>/head && git checkout --detach FETCH_HEAD`), diff, and frozen Intent Contract. Output exact `path:line` findings classified as `BLOCKER`, `FOLLOW_UP`, or `NIT`.
- **Panel Judge (`reviewer[bot]`):** Verifies every finding against the checked-out code, compares Blind Readback against `You said` and `Will do` / `Won't do`, treats any unapproved `Policy weakened` notice as a `BLOCKER`, drops false positives and nits, files deduplicated out-of-scope `bot-found` issues atomically, and emits `APPROVE` (with the 6-line Proof Card) or `CHANGES_REQUESTED`.

---

## 4. Six-Line PR Intent Proof Card Template

Posted as the body of `reviewer[bot]`'s native `APPROVE` review so the maintainer can verify intent on mobile in seconds:

```markdown
### Intent Proof Card (`issue #<N>`, contract `v<V>`)

- **Blind readback:** <3-line independent summary from diff-only reviewer>
- **Contract coverage:** A1 ✅ · A2 ✅ · A3 ✅ (Won't do respected ✅)
- **Diff & policy:** `<files>` files (`+<add>/-<del>`) · `Policy weakened`: none
- **CI & gates:** All required checks green on `<short_sha>` (`patch-id: <short_patch_id>`)
- **Follow-ups filed:** `#<M>` (`bot-found`) / none
- **Ready for review:** Promoted by `builder[bot]`; review requested from `@<OWNER_LOGIN>`
```
