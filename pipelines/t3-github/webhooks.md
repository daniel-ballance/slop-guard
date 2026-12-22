# T3 Code + GitHub Webhooks & Daily Sweep (Pipeline v2)

Concrete webhook definitions and daily sweep schedule implementing the **five tool-agnostic signals** in [`PIPELINE.md`](../../PIPELINE.md). Because T3 Code's `schedule_task` webhook `filters` are strictly AND-all (no OR groups, max 16 rules), **5 logical signals map to 6 physical T3 webhook tasks** (`1a`, `1b`, `2`, `3`, `4`, `5`) plus **1 daily `fixed_time` reconciliation sweep**.

Every webhook is a **doorbell** only: it wakes a short-lived T3 thread in an isolated worktree that runs the deterministic state-reconciler ([`reconciler.md`](./reconciler.md)) against canonical GitHub API state and then auto-settles.

---

## Shared Task & Security Settings

Configure every repository's T3 project with `defaultThreadEnvMode: "worktree"`. Register all **6 physical webhook tasks** (`1a`, `1b`, `2`, `3`, `4`, `5`) via `schedule_task` (`schedule.type: "webhook"`) with:

- `bindToCurrentThread: false`
- `maxDeliveryAgeMinutes: 1440`
- **Per-hook 32-byte random HMAC secret** (`X-Hub-Signature-256`, `encoding: "hex"`, `prefix: "sha256="`)
- `replayKey: "{{headers.x-github-delivery}}"`
- `coalesceWindowSeconds: 15` (collapses rapid bursts such as multi-comment edits or parallel check runs)
- **Supported T3 filter operators only** (`equals`, `notEquals`, `startsWith`, `in`, `exists`—AND-all, max 16; `notExists` is **not** supported)
- **Strict repository, fork/author, and sender allowlists** verified *after* HMAC validation so untrusted third-party accounts or external fork PRs on public repositories never wake a model.

Placeholders used below:

- `<owner>/<repo>`: Target GitHub repository full name (e.g., `daniel-ballance/slop-guard`).
- `<OWNER_LOGIN>`: Repository maintainer's GitHub login.
- `<PREFIX>`: Your GitHub App prefix (e.g., `db-agent`), giving `<PREFIX>-builder[bot]`, `<PREFIX>-reviewer[bot]`, `<PREFIX>-reporter[bot]`.

---

## Signal 1 — Intent Changed (Physical Tasks `1a` & `1b`)

Wakes `reviewer[bot]` to draft or revise (`vN+1`) an Intent Contract and assign the issue to `<OWNER_LOGIN>`. Because T3 `filters` are strictly AND-all, register **`1a` (`issues`)** and **`1b` (`issue_comment`)** as two separate physical T3 webhook tasks.

### Task 1a — Issue Opened or Edited

- **GitHub webhook events:** `["issues"]`
- **Coalesce key:** `intent-{{body.issue.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "issues"},
  {"path": "body.repository.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.action", "op": "in", "value": ["opened", "edited"]},
  {"path": "body.sender.login", "op": "in", "value": ["<OWNER_LOGIN>", "<PREFIX>-reporter[bot]"]},
  {"path": "body.issue.state", "op": "equals", "value": "open"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "no-agent"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "bot-found"}
]
```

### Task 1b — Maintainer Comment on Open Issue

- **GitHub webhook events:** `["issue_comment"]`
- **Coalesce key:** `intent-{{body.issue.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "issue_comment"},
  {"path": "body.repository.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.action", "op": "equals", "value": "created"},
  {"path": "body.sender.login", "op": "equals", "value": "<OWNER_LOGIN>"},
  {"path": "body.issue.state", "op": "equals", "value": "open"},
  {"path": "body.issue.html_url", "op": "startsWith", "value": "https://github.com/<owner>/<repo>/issues/"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "no-agent"}
]
```

*Notes:*

- Because T3 does not support a `notExists` operator, Task `1b` uses a positive `startsWith` match on `body.issue.html_url` (`/issues/` vs `/pull/` for PR comments) to filter out PR comments at the doorbell, and the reconciler performs a canonical issue-vs-PR check against the GitHub API.
- `bot-found` issues are excluded from `1a` so agent-filed follow-ups and self-reported bugs never self-trigger. If `<OWNER_LOGIN>` comments on a `bot-found` issue (`1b`) or applies `go` (Task `2`), the reconciler picks it up cleanly.
- If `<OWNER_LOGIN>` comments on an issue that already has an open `agent/*` PR, `reviewer[bot]` drafts `vN+1`, strips stale `go`, assigns `<OWNER_LOGIN>`, and pauses automated PR transitions until `<OWNER_LOGIN>` re-applies `go` (see [`reconciler.md`](./reconciler.md)).

---

## Signal 2 — Intent Authorized (`go`) (Physical Task `2`)

Wakes the reconciler when `<OWNER_LOGIN>` applies or removes `go`.

- **GitHub webhook events:** `["issues"]`
- **Coalesce key:** `go-{{body.issue.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "issues"},
  {"path": "body.repository.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.action", "op": "in", "value": ["labeled", "unlabeled"]},
  {"path": "body.label.name", "op": "equals", "value": "go"},
  {"path": "body.sender.login", "op": "equals", "value": "<OWNER_LOGIN>"},
  {"path": "body.issue.state", "op": "equals", "value": "open"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "no-agent"}
]
```

*Security note for public repositories:* If an untrusted external user opens an issue, Task `1a` ignores it. After inspecting the external issue, the maintainer either comments (`1b`) to draft a contract or applies `go` (Task `2`). Because `builder[bot]` reads **only the frozen contract** drafted by `reviewer[bot]`—never the raw third-party issue body—prompt injection from public issues is blocked at the contract boundary.

---

## Signal 3 — Evidence Ready (CI Completed on `agent/*`) (Physical Task `3`)

Replaces v1's `agent:review` label and long-lived PR watcher threads with native CI completion events.

- **GitHub webhook events:** `["workflow_run"]`
- **Coalesce key:** `ci-{{body.workflow_run.head_branch}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "workflow_run"},
  {"path": "body.repository.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.action", "op": "equals", "value": "completed"},
  {"path": "body.workflow_run.head_repository.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.workflow_run.head_branch", "op": "startsWith", "value": "agent/"},
  {"path": "body.workflow_run.event", "op": "in", "value": ["pull_request", "push"]},
  {"path": "body.sender.login", "op": "in", "value": ["<OWNER_LOGIN>", "<PREFIX>-builder[bot]"]}
]
```

*Reconciler behavior:* Look up the open canonical `agent/*` PR matching `head_branch` (verified same-repo `headRepository == <owner>/<repo>` and authored by `<PREFIX>-builder[bot]`), confirm active authorization holds on the linked issue, and verify `head_sha` matches the PR's current `headRefOid`. If **any** required workflow on `head_sha` is still pending, emit `noop`. If any required workflow failed, `reviewer[bot]` submits a `REQUEST_CHANGES` review (resulting state: `CHANGES_REQUESTED`, deduplicated per `headRefOid`) citing the exact failing job/log within the 3-round cap, else escalates. If all required workflows passed, check the persisted `(git patch-id --verbatim, contract_sha256)` cache; on miss, run Blind Readback + Review Panel.

---

## Signal 4 — Changes Requested (Physical Task `4`)

Wakes `builder[bot]` on the existing canonical `agent/*` PR whenever either `reviewer[bot]` (from red CI or panel blockers) or `<OWNER_LOGIN>` submits a native `REQUEST_CHANGES` review (state `changes_requested`).

- **GitHub webhook events:** `["pull_request_review"]`
- **Coalesce key:** `pr-changes-{{body.pull_request.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "pull_request_review"},
  {"path": "body.repository.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.action", "op": "equals", "value": "submitted"},
  {"path": "body.review.state", "op": "equals", "value": "changes_requested"},
  {"path": "body.sender.login", "op": "in", "value": ["<OWNER_LOGIN>", "<PREFIX>-reviewer[bot]"]},
  {"path": "body.pull_request.state", "op": "equals", "value": "open"},
  {"path": "body.pull_request.head.repo.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.pull_request.head.ref", "op": "startsWith", "value": "agent/"},
  {"path": "body.pull_request.user.login", "op": "equals", "value": "<PREFIX>-builder[bot]"}
]
```

*Reconciler behavior:* Confirm the full Active Authorization Precondition holds on the linked issue (open, `go` applied by `actor.login == <OWNER_LOGIN>`, lacks `no-agent`, fresh contract with `contract.updated_at < go_applied_at` and matching canonical `source_sha256`, no later merged/closed canonical PR) and compute the deterministic unified fix round count (distinct superseded `commit_id`s with `CHANGES_REQUESTED` reviews plus failed-without-push `builder[bot]` attempts at or after `<OWNER_LOGIN>`'s most recent action). If rounds `< 3`, acquire the per-repo slot lock/lease and wake `builder[bot]` to fix verified blockers, re-run local gates, push to the same `agent/*` branch, and resolve addressed threads (recording a failed-without-push attempt if it exits without pushing). If rounds `>= 3`, escalate to `<OWNER_LOGIN>` without auto-settling.

---

## Signal 5 — Slot Free (PR Closed / Merged) (Physical Task `5`)

Releases the 1-active-PR slot when a canonical `agent/*` PR closes.

- **GitHub webhook events:** `["pull_request"]`
- **Coalesce key:** `slot-free-{{body.pull_request.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "pull_request"},
  {"path": "body.repository.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.action", "op": "equals", "value": "closed"},
  {"path": "body.pull_request.head.repo.full_name", "op": "equals", "value": "<owner>/<repo>"},
  {"path": "body.pull_request.head.ref", "op": "startsWith", "value": "agent/"},
  {"path": "body.pull_request.user.login", "op": "equals", "value": "<PREFIX>-builder[bot]"},
  {"path": "body.sender.login", "op": "in", "value": ["<OWNER_LOGIN>", "<PREFIX>-builder[bot]"]}
]
```

*Reconciler behavior:*

- **Merged (`pull_request.merged == true`):** If the merged PR's canonically linked issue (`Closes #<N>`) is still open and `pr.merged_at > latest <OWNER_LOGIN> go_applied_at`, strip stale `go` via `reviewer[bot]` (never stripping a newer `go` applied after merge). Scan open issues carrying `go`, stripping any `go` whose latest `labeled` timeline event has `actor.login != <OWNER_LOGIN>` via `reviewer[bot]`. Filter to issues that satisfy the full Active Authorization Precondition (open, `<OWNER_LOGIN>`-applied `go`, lacks `no-agent`, fresh frozen contract with `contract.updated_at < go_applied_at` and matching canonical `source_sha256`, and **no** linked canonical `agent/*` PR merged after `go_applied_at`), then acquire the per-repo slot lock to start the oldest eligible issue in the freed slot.
- **Closed unmerged (`pull_request.merged == false`):** Only if `pr.closed_at > latest <OWNER_LOGIN> go_applied_at` **and** no newer open canonical `agent/*` PR exists for the linked issue, strip `go` via `reviewer[bot]` (so a rejected attempt does not silently restart while a delayed close webhook cannot strip a newer `go`) and leave a brief note on the issue; then advance the freed slot by starting the oldest *other* eligible queued `go` issue (or emit `noop` and settle if none are queued).

---

## Daily Reconciliation Sweep (Fixed-Time Schedule)

Webhooks can be dropped during host restarts, network blips, or GitHub delivery outages. Register one recurring `fixed_time` task per repository via T3 `schedule_task`—using `{"type": "fixed_time", "timeOfDay": "06:17"}` (with optional `weekdays` array of ints `0..6`, **not** cron syntax)—that runs the **exact same deterministic reconciler** with zero webhook payload:

```json
{
  "type": "fixed_time",
  "timeOfDay": "06:17"
}
```

1. Fetch all open canonical `agent/*` PRs (same-repo `<owner>/<repo>`, authored by `<PREFIX>-builder[bot]`, linked via `Closes #<N>`), closed canonical `agent/*` PRs (both **merged** and **unmerged**) linked to open `go` issues, and open issues lacking `no-agent` that either carry `go` or were recently updated by `<OWNER_LOGIN>` / `<PREFIX>-reporter[bot]`.
2. **Heal unauthorized, merged, and rejected `go` labels first:** For each open `go` issue:
   - Verify the latest `go` `labeled` timeline event has `actor.login == <OWNER_LOGIN>`; if applied by anyone else (including `reviewer[bot]` or `reporter[bot]`), strip `go` via `reviewer[bot]`.
   - If a linked canonical `agent/*` PR (`Closes #<N>`) was **merged** after `go_applied_at` and the issue remained open, strip stale `go` via `reviewer[bot]` and exclude it from rebuilds.
   - If a linked canonical `agent/*` PR was **closed unmerged** after `go_applied_at` and no newer open canonical `agent/*` PR exists for the issue, strip `go` via `reviewer[bot]` and post a brief note so a missed Signal 5 webhook never restarts a rejected build.
3. Reconcile any active canonical `agent/*` PR next (verify full Active Authorization Precondition including live `source_sha256` match, stale-contract pause, missed CI completion with green-CI re-review guard, unaddressed `CHANGES_REQUESTED` under the per-repo slot lock and unified 3-round + failed-attempt cap, or approved Draft PR awaiting `builder[bot]` `pr ready`).
4. If no active canonical `agent/*` PR exists, acquire the per-repo slot lock and check whether an oldest eligible `go` issue (passing all Active Authorization Precondition checks and unified `< 3` attempt cap) is waiting; if so, start it.
5. Check whether any open non-`bot-found` maintainer issue lacks a current Intent Contract or has a live canonical `source_sha256` that differs from its latest contract (catching both missed `issues.edited` webhooks and unabsorbed maintainer comments); if so, draft/revise `vN+1`, strip stale `go` if set, and assign `<OWNER_LOGIN>` (pausing any open canonical PR).
6. Emit `noop` and auto-settle if tracker state is already convergent.
