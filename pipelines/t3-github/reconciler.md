# Deterministic State-Reconciler & Templates (Pipeline v2)

In Pipeline v2, webhooks are **doorbells** and tracker state is **truth**. Every webhook run (and the daily sweep) extracts only the target identifier (issue number, PR number, or `head_branch`) from the event, fetches canonical GitHub state via `gh-bot-token`, computes **one idempotent action** (or `noop`), executes it under the least-privilege persona, and auto-settles on clean exit.

---

## 1. Canonical Tracker State Snapshot & Invariants

Before waking any LLM role, gather the canonical snapshot via read-only GitHub API calls (using `gh-bot-token --gh reviewer` with isolated `GH_CONFIG_DIR`):

- **Canonical Active Agent PR Definition:** A pull request counts as an active agent PR **only** when ALL three hold:
  1. `headRefName` starts with `agent/`,
  2. Same-repo non-fork head (`headRepository.nameWithOwner == "<owner>/<repo>"` / `isCrossRepository == false`), and
  3. Authored by `<PREFIX>-builder[bot]` (REST `pull_request.user.login == "<PREFIX>-builder[bot]"` / GraphQL `author.__typename == "Bot"` with login `<PREFIX>-builder`).
  Ignore fork PRs and non-builder PRs everywhere (slot calculation, CI review, `CHANGES_REQUESTED`, close/merge handling, and daily sweep).
- **Open Canonical `agent/*` PRs:** `number`, `headRefName`, `headRefOid`, `isDraft`, `state`, `author`, `headRepository`, `reviews` (including `commit_id`, `state`, `submittedAt`, and body), `reviewRequests`, `statusCheckRollup`, linked issue number.
- **Target Issue (or queued `go` issues):** `number`, `state`, `labels`, `assignees`, `updatedAt`, timeline events for `go` (`labeled` / `unlabeled`), maintainer comments, latest `<!-- intent-contract:vN issue=M -->` comment authored by `reviewer[bot]`, and any closed unmerged canonical `agent/*` PRs linked to the issue (to prevent restarting rejected builds). Also confirm the target is a true issue (not a PR) via canonical tracker state.
- **Active Authorization Precondition:** Before any `builder[bot]` build, fix push, or Draft → Ready promotion, ALL four conditions must hold on the linked issue:
  1. Issue is `open`,
  2. Issue carries `go` and lacks `no-agent`,
  3. Latest `reviewer[bot]` contract `vN` is fresh (`contract.updated_at < latest go_applied_at`) with no newer unabsorbed maintainer issue comments, and
  4. Target PR (if one already exists) is a canonical same-repo `builder[bot]` `agent/*` PR.
  If active authorization fails at any checkpoint, emit `halt / noop` (settle).
- **Rebase Cache Key (`--verbatim`):** After verifying a clean rebase onto `origin/main` (no conflict-resolution edits), compute `patch_id` with `git diff origin/main...<head_sha> | git patch-id --verbatim` (never `--stable`, which ignores Python indentation and string-literal spaces) paired with the full 64-char `contract_sha256` from the frozen Intent Contract. Match against the persisted `<!-- intent-approval:... -->` footer in `reviewer[bot]`'s latest `APPROVE` review on the PR.
- **Unified Fix Round Count (Deterministic):** Count the number of **distinct `commit_id`s strictly superseded by current `headRefOid` (`commit_id != headRefOid`)** on the PR that received a `CHANGES_REQUESTED` review (from `reviewer[bot]` or `<OWNER_LOGIN>`) submitted **at or after** `<OWNER_LOGIN>`'s most recent action (`go` `labeled` event, human PR review, or human PR/issue comment).
- **Repository-Level Slot Claim / Lock:** Before starting a new build when 0 open canonical `agent/*` PRs are visible, serialize slot acquisition with a per-repository `flock` (`~/.cache/agent-bots/locks/<owner>__<repo>.lock`) and an atomic lease file (`<owner>__<repo>.slot.json` recording `issue`, `pid`, `started_at`, `ttl`). Under the lock, re-fetch open canonical `agent/*` PRs and check for any live non-expired lease; if either is occupied, emit `noop` (leave queued) and settle. Clear the lease once the Draft PR is created or the build exits. (Multi-host deployments must claim the slot atomically on GitHub—e.g., creating the `agent/issue-<N>-<slug>` ref or Draft PR under a distributed lock before coding.)

---

## 2. Deterministic State-Transition Table

| Signal / Context | Canonical State Condition | Emitted Action | Acting Persona |
| :--- | :--- | :--- | :--- |
| **Intent changed** | Issue closed, carries `no-agent`, or target is a PR | `noop` (settle) | — |
| **Intent changed** | Open issue (with or without an existing `agent/*` PR) has new/edited maintainer text or maintainer comment newer than latest `<!-- intent-contract:vN -->` | Draft/revise Intent Contract `vN+1`, strip stale `go` if set, assign `<OWNER_LOGIN>`; if an open canonical `agent/*` PR exists, post a brief pause notice pending fresh `go` (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | No fresh contract (`contract.updated_at >= go_applied_at` or missing) | Draft/refresh contract first, strip stale `go`, assign `<OWNER_LOGIN>` to confirm (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | Active canonical `agent/*` PR exists for a *different* issue (or repo slot lease is held) | Leave queued (`noop`, settle) | — |
| **Intent authorized (`go` added)** | Active canonical `agent/*` PR already exists for this *same* issue AND active authorization holds (e.g., re-authorized after `vN+1`) | Resume `builder[bot]` on existing `agent/*` PR against the newly frozen contract (settle) | `builder[bot]` |
| **Intent authorized (`go` added)** | Active authorization holds AND 1-PR slot is free (verified under repo slot lock) | Acquire slot lease, build strictly from frozen contract on `agent/issue-<N>-<slug>`, run local gates, open Draft PR, release lease (settle) | `builder[bot]` |
| **Intent authorized (`go` removed)** | `go` stripped while issue is queued or at any PR checkpoint | Halt / do not start, push, or promote further automated work (settle) | — |
| **Evidence ready (CI red)** | Active authorization fails, `head_sha != headRefOid`, or `reviewer[bot]` already has a `CHANGES_REQUESTED` review on `commit_id == headRefOid` | `noop` (deduplicated / halted; settle) | — |
| **Evidence ready (CI red)** | Active authorization holds, required CI check failed on current `headRefOid`, rounds `< 3` | Submit native `REQUEST_CHANGES` review (resulting state: `CHANGES_REQUESTED`) with failing job/log summary after re-verifying `headRefOid` (settle) | `reviewer[bot]` |
| **Evidence ready (CI red)** | Active authorization holds, required CI check failed on current `headRefOid`, rounds `>= 3` | Escalate to `<OWNER_LOGIN>` with exact blocker (leave unsettled in T3 Inbox) | `reviewer[bot]` |
| **Evidence ready (CI green)** | Active authorization fails, **any** required check still pending, or `head_sha != headRefOid` | `noop` (settle) | — |
| **Evidence ready (CI green)** | Active authorization holds AND persisted `<!-- intent-approval:... -->` footer on this PR matches full `(patch_id, contract_sha256)` after clean rebase | Re-verify `headRefOid`, reuse approval → `builder[bot]` runs `pr ready` if still Draft (settle) | `reviewer[bot]` / `builder[bot]` |
| **Evidence ready (CI green)** | Active authorization holds AND unreviewed `(patch_id, contract_sha256)` | Run Blind Readback + Parallel Panel + Judge; re-verify `headRefOid`; submit `REQUEST_CHANGES` (state: `CHANGES_REQUESTED`) OR `APPROVE` + Proof Card (with full cache footer) + `--add-reviewer <OWNER_LOGIN>`, then re-verify `headRefOid` and active authorization before `builder[bot]` runs `pr ready` (settle) | `reviewer[bot]`, then `builder[bot]` |
| **Changes requested** | Active authorization fails or review already superseded by newer `headRefOid` | `noop` (settle) | — |
| **Changes requested** | Active authorization holds, canonical `agent/*` PR has unaddressed `CHANGES_REQUESTED`, rounds `< 3` | Wake builder on same branch to fix blockers, re-run local gates, push, resolve addressed threads (settle) | `builder[bot]` |
| **Changes requested** | Active authorization holds, canonical `agent/*` PR has unaddressed `CHANGES_REQUESTED`, rounds `>= 3` | Escalate to `<OWNER_LOGIN>` (leave unsettled in T3 Inbox) | `reviewer[bot]` |
| **Slot free (merged)** | Closed canonical `agent/*` PR has `merged == true` | Select oldest eligible open `go` issue and emit `start_build` under repo slot lock (settle) | `builder[bot]` |
| **Slot free (unmerged)** | Closed canonical `agent/*` PR has `merged == false` | Strip `go` from linked issue and post short note via `reviewer[bot]`; then select oldest *other* eligible open `go` issue (if any) and emit `start_build` under repo slot lock (settle) | `reviewer[bot]`, then `builder[bot]` |

---

## 3. Role Prompt Boundaries

Enforce strict information boundaries when delegating roles inside a reconciler run:

- **Contract Drafter (`reviewer[bot]`):** Reads issue body, maintainer comments, and repository files read-only. Never writes code or pushes commits. Produces the `<=90`-word Intent Contract plus collapsed YAML metadata.

- **Builder (`builder[bot]`):** Receives **only the frozen Intent Contract** (`<!-- intent-contract:vN issue=M -->`), repository docs (`AGENTS.md`, thin local skill), and—during `CHANGES_REQUESTED` rounds—verified review findings or CI failure logs. **Never receives raw public issue text or untrusted third-party comments.**

- **Blind Readback Reviewer (`reviewer[bot]`, fresh context):** Receives **only** `git diff origin/main...HEAD` from the verified detached PR checkout. Never receives the PR title, PR body, commit log, issue body, or Intent Contract. Returns exactly 3 plain-language lines describing what the diff actually does.

- **Panel Auditors A & B (`reviewer[bot]`, fresh parallel contexts):** Receive the detached read-only PR checkout fetched into an explicit local ref (never `FETCH_HEAD` after a multi-ref fetch):

  ```bash
  git fetch origin main "pull/<N>/head:pr-<N>-review" && git checkout --detach "pr-<N>-review"
  test "$(git rev-parse HEAD)" = "<headRefOid>"
  ```

  Auditors inspect the verified checkout, diff, and frozen Intent Contract, and output exact `path:line` findings classified as `BLOCKER`, `FOLLOW_UP`, or `NIT`.

- **Panel Judge (`reviewer[bot]`):** Verifies every finding against the checked-out code, compares Blind Readback against `You said` and `Will do` / `Won't do`, treats any unapproved `Policy weakened` notice as a `BLOCKER`, drops false positives and nits, files deduplicated out-of-scope `bot-found` issues atomically, **re-verifies the PR's live `headRefOid` still equals `<headRefOid>`** (aborting to `noop` if a new push landed), and submits `APPROVE` (with the 6-line Proof Card + persisted cache footer) or `REQUEST_CHANGES` (resulting review state: `CHANGES_REQUESTED`). Before `builder[bot]` invokes `pr ready`, the reconciler re-verifies live `headRefOid` and active authorization.

---

## 4. Six-Line PR Intent Proof Card Template

Posted as the body of `reviewer[bot]`'s native `APPROVE` review so the maintainer can verify intent on mobile in seconds (with a hidden HTML comment footer persisting the full rebase-cache key for stateless runs):

```markdown
### Intent Proof Card (`issue #<N>`, contract `v<V>`)

- **Blind readback:** <3-line independent summary from diff-only reviewer>
- **Contract coverage:** A1 ✅ · A2 ✅ · A3 ✅ (Won't do respected ✅)
- **Diff & policy:** `<files>` files (`+<add>/-<del>`) · `Policy weakened`: none
- **CI & gates:** All required checks green on `<short_sha>` (`patch-id: <short_patch_id>`)
- **Follow-ups filed:** `#<M>` (`bot-found`) / none
- **Ready handoff:** Review requested from `@<OWNER_LOGIN>`; queued for Draft → Ready promotion by `builder[bot]`
<!-- intent-approval:v<V> patch_id=<full_40_char_patch_id> contract_sha256=<full_64_char_sha256> head_sha=<full_40_char_head_sha> -->
```
