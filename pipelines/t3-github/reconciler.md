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
- **Open Canonical `agent/*` PRs:** `number`, `headRefName`, `headRefOid`, `isDraft`, `state`, `author`, `headRepository`, `body`, `reviews` (including `commit_id`, `state`, `submittedAt`, dismissal metadata, and body), `reviewRequests`, `statusCheckRollup`, and canonical linked issue number (defined by the mandatory `Closes #<N>` line in `builder[bot]`'s Draft PR body, matching `agent/issue-<N>-<slug>`).
- **Target Issue (or queued `go` issues):** `number`, `state`, `title`, `body`, `labels`, `assignees`, `updatedAt`, timeline events for `go` (`labeled` / `unlabeled`, including `actor.login` and `created_at`), maintainer comments (`id`, `updated_at`, `body` authored by `<OWNER_LOGIN>`), latest `<!-- intent-contract:vN issue=M -->` comment authored by `reviewer[bot]` (and its embedded `source_sha256`), `<!-- builder-attempt-failed:... -->` markers, and any closed canonical `agent/*` PRs (both **merged** and **unmerged**) linked via `Closes #<N>` to the issue. Also confirm the target is a true issue (not a PR) via canonical tracker state.
- **Canonical Content Hashes (`source_sha256` & `contract_sha256`):**
  - `source_sha256`: lowercase hex SHA-256 of the canonical UTF-8 JSON (sorted keys, compact separators, LF-normalized strings) `{"title": issue.title, "body": issue.body, "maintainer_comments": [{"id": c.id, "updated_at": c.updated_at, "body": c.body}, ...]}` ordered by ascending `id` for comments authored by `<OWNER_LOGIN>` (excluding bot comments).
  - `contract_sha256`: lowercase hex SHA-256 of the UTF-8, LF-normalized (`\r\n` → `\n`, trailing whitespace trimmed) full comment body of `reviewer[bot]`'s frozen `<!-- intent-contract:vN issue=M -->` comment.
- **Active Authorization Precondition:** Before any `builder[bot]` build, fix push, or Draft → Ready promotion—and when selecting eligible queued `go` issues—ALL five conditions must hold on the linked issue:
  1. Issue is `open`.
  2. Issue carries `go`, lacks `no-agent`, and the **latest `go` `labeled` timeline event has `actor.login == <OWNER_LOGIN>`** (if `go` was applied by anyone else—including `reviewer[bot]` or `reporter[bot]`—strip `go` via `reviewer[bot]` and halt).
  3. Latest `reviewer[bot]` contract `vN` is fresh: `contract.updated_at < latest go_applied_at`, its embedded `source_sha256` equals the live canonical `source_sha256` of the issue title/body + maintainer comments, and no newer unabsorbed maintainer issue comments exist.
  4. No linked canonical `agent/*` PR (`Closes #<N>`) was merged or closed unmerged after `latest go_applied_at` (`pr.merged_at > go_applied_at` or `pr.closed_at > go_applied_at`). If a linked canonical PR was merged after `go_applied_at` and the issue remained open, strip stale `go` via `reviewer[bot]` and exclude it from eligibility.
  5. Target PR (if one already exists) is a canonical same-repo `builder[bot]` `agent/*` PR.
  If active authorization fails at any checkpoint, emit `halt / noop` (settle).
- **Rebase Cache Key (`--verbatim`):** After verifying a clean rebase onto `origin/main` (no conflict-resolution edits), compute `patch_id` with `git diff origin/main...<head_sha> | git patch-id --verbatim` (never `--stable`, which ignores Python indentation and string-literal spaces) paired with the full 64-char `contract_sha256` (defined above). Match against the persisted `<!-- intent-approval:... -->` footer in `reviewer[bot]`'s latest `APPROVE` review on the PR—including one automatically `DISMISSED` by GitHub's stale-approval protection on rebase, **never** one manually dismissed by `<OWNER_LOGIN>` (verify dismissal actor/event) and **never** one superseded by a later `CHANGES_REQUESTED` review from `reviewer[bot]` or `<OWNER_LOGIN>`. On a valid cache hit, `reviewer[bot]` posts a fresh lightweight `APPROVE` on the new `headRefOid` (referencing the Proof Card with an updated `<!-- intent-approval:... head_sha=<headRefOid> -->` footer) and ensures `--add-reviewer <OWNER_LOGIN>` before `builder[bot]` runs `pr ready`.
- **Unified Fix Round Count & Failed-Attempt Ledger (Deterministic):** Count the sum of: (a) **distinct `commit_id`s strictly superseded by current `headRefOid` (`commit_id != headRefOid`)** on the PR that received a `CHANGES_REQUESTED` review (from `reviewer[bot]` or `<OWNER_LOGIN>`) submitted **at or after** `<OWNER_LOGIN>`'s most recent action (`go` `labeled` event, human PR review, or human PR/issue comment), **plus** (b) **failed-without-push `builder[bot]` attempts** recorded at or after `<OWNER_LOGIN>`'s most recent action. Whenever any `builder[bot]` run (new build, resumed build, or fix run) fails local verification or exits without pushing a commit / opening the Draft PR, record the failure via `reviewer[bot]` using a concise marker comment `<!-- builder-attempt-failed:issue=<N> pr=<P|none> head_sha=<headRefOid|none> ts=<ISO8601> -->` on the PR (or on the issue if no PR exists yet) and append to a local fallback ledger (`~/.cache/agent-bots/locks/<owner>__<repo>.attempts.json`). Counting both prevents daily sweeps and retries from looping indefinitely when `builder[bot]` fails without pushing.
- **Repository-Level Slot Lock / Lease (Every Builder Run):** Serialize **every** `builder[bot]` run—new builds, resumed builds (`vN+1`), and `CHANGES_REQUESTED` fix runs—with a per-repository `flock` (`~/.cache/agent-bots/locks/<owner>__<repo>.lock`) and an atomic lease file (`<owner>__<repo>.slot.json` recording `mode`, `issue`, `pr`, `head_sha`, `pid`, `started_at`, `ttl`). Under the lock, re-fetch canonical open `agent/*` PRs and check for any live non-expired lease: for new builds, emit `noop` (leave queued) if any open canonical `agent/*` PR or live lease exists; for resumed or fix runs, emit `noop` if any live lease exists or the target PR/head changed. Always release the lease on exit (recording a failed-without-push attempt if the run failed without pushing). (Multi-host deployments must claim the slot atomically on GitHub—e.g., creating the `agent/issue-<N>-<slug>` ref or Draft PR under a distributed lock before coding.)

---

## 2. Deterministic State-Transition Table

| Signal / Context | Canonical State Condition | Emitted Action | Acting Persona |
| :--- | :--- | :--- | :--- |
| **Intent changed** | Issue closed, carries `no-agent`, or target is a PR | `noop` (settle) | — |
| **Intent changed** | Open issue (with or without an existing `agent/*` PR) has `source_sha256` mismatch against latest `<!-- intent-contract:vN -->` (issue edit or maintainer comment) or lacks a contract | Draft/revise Intent Contract `vN+1` with fresh `source_sha256`, strip stale `go` if set, assign `<OWNER_LOGIN>`; if an open canonical `agent/*` PR exists, post a brief pause notice pending fresh `go` (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | Latest `go` `labeled` timeline event has `actor.login != <OWNER_LOGIN>` | Strip unauthorized `go` and emit `noop` (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | No fresh contract (`contract.updated_at >= go_applied_at`, missing, or `source_sha256` mismatch) | Draft/refresh contract first, strip stale `go`, assign `<OWNER_LOGIN>` to confirm (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | Linked canonical `agent/*` PR (`Closes #<N>`) already merged after `go_applied_at` | Strip stale `go` if issue remained open and emit `noop` (settle) | `reviewer[bot]` |
| **Intent authorized (`go` added)** | Active canonical `agent/*` PR exists for a *different* issue (or repo slot lease is held) | Leave queued (`noop`, settle) | — |
| **Intent authorized (`go` added)** | Active canonical `agent/*` PR already exists for this *same* issue AND active authorization holds (e.g., re-authorized after `vN+1`) | Acquire repo slot lock/lease; if unified rounds `>= 3`, escalate; else resume `builder[bot]` on existing `agent/*` PR against the newly frozen contract (record failed-without-push attempt if no push lands), release lease (settle) | `builder[bot]` |
| **Intent authorized (`go` added)** | Active authorization holds AND 1-PR slot is free (verified under repo slot lock) | Acquire repo slot lock/lease; if unified rounds `>= 3`, escalate; else build strictly from frozen contract on `agent/issue-<N>-<slug>`, run local gates, open Draft PR with `Closes #<N>` in body (record failed-without-push attempt if run fails without pushing), release lease (settle) | `builder[bot]` |
| **Intent authorized (`go` removed)** | `go` stripped while issue is queued or at any PR checkpoint | Halt / do not start, push, or promote further automated work (settle) | — |
| **Evidence ready (CI red)** | Active authorization fails, `head_sha != headRefOid`, or `reviewer[bot]` already has a `CHANGES_REQUESTED` review on `commit_id == headRefOid` | `noop` (deduplicated / halted; settle) | — |
| **Evidence ready (CI red)** | Active authorization holds, required CI check failed on current `headRefOid`, unified rounds `< 3` | Submit native `REQUEST_CHANGES` review (resulting state: `CHANGES_REQUESTED`) with failing job/log summary after re-verifying `headRefOid` (settle) | `reviewer[bot]` |
| **Evidence ready (CI red)** | Active authorization holds, required CI check failed on current `headRefOid`, unified rounds `>= 3` | Escalate to `<OWNER_LOGIN>` with exact blocker: run `--add-reviewer <OWNER_LOGIN>` on the PR and leave unsettled in T3 Inbox | `reviewer[bot]` |
| **Evidence ready (CI green)** | Active authorization fails, **any** required check still pending, `head_sha != headRefOid`, `headRefOid` has an unaddressed `CHANGES_REQUESTED` review (from `reviewer[bot]` or `<OWNER_LOGIN>`), OR `headRefOid` already has an active `APPROVED` review from `reviewer[bot]` whose `<!-- intent-approval:... -->` footer matches the current `contract_sha256` on a Ready (non-Draft) PR | `noop` (settle) | — |
| **Evidence ready (CI green)** | Active authorization holds, `headRefOid` already has an active `APPROVED` review from `reviewer[bot]` whose `<!-- intent-approval:... -->` footer matches the current `contract_sha256`, and PR is still Draft | Re-verify `headRefOid` and active authorization, ensure `--add-reviewer <OWNER_LOGIN>`, and have `builder[bot]` run `pr ready` without re-reviewing (settle) | `reviewer[bot]` / `builder[bot]` |
| **Evidence ready (CI green)** | Active authorization holds, no active `APPROVED` on `headRefOid` (e.g., system-dismissed after clean rebase), AND non-owner-dismissed, non-superseded `<!-- intent-approval:... -->` footer matches full `(patch_id, contract_sha256)` | Re-verify `headRefOid`; `reviewer[bot]` posts a fresh lightweight `APPROVE` on `headRefOid` (referencing Proof Card + updated cache footer) + `--add-reviewer <OWNER_LOGIN>`; re-verify `headRefOid` + active authorization before `builder[bot]` runs `pr ready` if still Draft (settle) | `reviewer[bot]`, then `builder[bot]` |
| **Evidence ready (CI green)** | Active authorization holds AND unreviewed `(patch_id, contract_sha256)` with no unaddressed `CHANGES_REQUESTED` | Run Blind Readback + Parallel Panel + Judge; re-verify `headRefOid`; submit `REQUEST_CHANGES` (state: `CHANGES_REQUESTED`) OR `APPROVE` + Proof Card (with full cache footer) + `--add-reviewer <OWNER_LOGIN>`, then re-verify `headRefOid` and active authorization before `builder[bot]` runs `pr ready` (settle) | `reviewer[bot]`, then `builder[bot]` |
| **Changes requested** | Active authorization fails, review already superseded by newer `headRefOid`, or repo slot lease is held | `noop` (settle) | — |
| **Changes requested** | Active authorization holds, canonical `agent/*` PR has unaddressed `CHANGES_REQUESTED`, unified rounds `< 3` | Acquire repo slot lock/lease, wake `builder[bot]` on same branch to fix blockers, re-run local gates, push, resolve addressed threads (record failed-without-push attempt if run fails without pushing), release lease (settle) | `builder[bot]` |
| **Changes requested** | Active authorization holds, canonical `agent/*` PR has unaddressed `CHANGES_REQUESTED`, unified rounds `>= 3` | Escalate to `<OWNER_LOGIN>`: run `--add-reviewer <OWNER_LOGIN>` on the PR and leave unsettled in T3 Inbox | `reviewer[bot]` |
| **Slot free (merged)** | Closed canonical `agent/*` PR has `merged == true` | If linked issue (`Closes #<N>`) is still open AND `pr.merged_at > latest <OWNER_LOGIN> go_applied_at`, strip stale `go` via `reviewer[bot]`; strip any unauthorized `go` (`actor.login != <OWNER_LOGIN>`); exclude any issue with a linked canonical `agent/*` PR merged after its latest `<OWNER_LOGIN>` `go` event; select oldest remaining eligible open `go` issue and emit `start_build` under repo slot lock (settle) | `reviewer[bot]`, then `builder[bot]` |
| **Slot free (unmerged)** | Closed canonical `agent/*` PR has `merged == false` | Only if `pr.closed_at > latest <OWNER_LOGIN> go_applied_at` AND no newer open canonical `agent/*` PR exists for the linked issue, strip `go` and post a short note via `reviewer[bot]` (never strip newer `go`); then select oldest *other* eligible open `go` issue (if any) and emit `start_build` under repo slot lock (settle) | `reviewer[bot]`, then `builder[bot]` |

---

## 3. Role Prompt Boundaries

Enforce strict information boundaries when delegating roles inside a reconciler run:

- **Contract Drafter (`reviewer[bot]`):** Reads issue body, maintainer comments, and repository files read-only. Never writes code or pushes commits. Produces the `<=90`-word Intent Contract plus collapsed YAML metadata.

- **Builder (`builder[bot]`):** Receives **only the frozen Intent Contract** (`<!-- intent-contract:vN issue=M -->`), repository docs (`AGENTS.md`, thin local skill), and—during `CHANGES_REQUESTED` rounds—verified review findings or CI failure logs. **Never receives raw public issue text or untrusted third-party comments.**

- **Blind Readback Reviewer (`reviewer[bot]`, fresh context):** Receives **only** `git diff origin/main...HEAD` from the verified detached PR checkout. Never receives the PR title, PR body, commit log, issue body, or Intent Contract. Returns exactly 3 plain-language lines describing what the diff actually does.

- **Panel Auditors A & B (`reviewer[bot]`, fresh parallel contexts):** Receive the detached read-only PR checkout fetched into a forced private ref (handles rebases/force-pushes cleanly; never `FETCH_HEAD` after a multi-ref fetch):

  ```bash
  git fetch origin main "+pull/<N>/head:refs/review/pr-<N>" && git checkout --detach "refs/review/pr-<N>" && test "$(git rev-parse HEAD)" = "<headRefOid>"
  ```

  Fail closed (abort the review and emit `noop` / error without approving) if `git fetch`, `git checkout --detach`, or `git rev-parse HEAD == <headRefOid>` fails. Auditors inspect the verified checkout, diff, and frozen Intent Contract, and output exact `path:line` findings classified as `BLOCKER`, `FOLLOW_UP`, or `NIT`.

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
