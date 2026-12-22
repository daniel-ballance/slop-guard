# T3 Code + GitHub Webhooks & Daily Sweep (Pipeline v2)

Concrete webhook definitions and daily sweep schedule for the **five tool-agnostic signals** in [`PIPELINE.md`](../../PIPELINE.md). Every webhook is a **doorbell** only: it wakes a short-lived T3 thread in an isolated worktree that runs the deterministic state-reconciler ([`reconciler.md`](./reconciler.md)) against canonical GitHub API state and then auto-settles.

---

## Shared Task & Security Settings

Configure every repository's T3 project with `defaultThreadEnvMode: "worktree"`. Register all five webhook tasks via `schedule_task` with:

- `bindToCurrentThread: false`
- `maxDeliveryAgeMinutes: 1440`
- **Per-hook 32-byte random HMAC secret** (`X-Hub-Signature-256`, `encoding: "hex"`, `prefix: "sha256="`)
- `replayKey: "{{headers.x-github-delivery}}"`
- `coalesceWindowSeconds: 15` (collapses rapid bursts such as multi-comment edits or parallel check runs)
- **Strict sender allowlists** verified *after* HMAC validation so untrusted third-party GitHub accounts on public repositories never wake a model.

Placeholders used below:

- `<OWNER_LOGIN>`: Repository maintainer's GitHub login.
- `<PREFIX>`: Your GitHub App prefix (e.g., `db-agent`), giving `<PREFIX>-builder[bot]`, `<PREFIX>-reviewer[bot]`, `<PREFIX>-reporter[bot]`.

---

## Webhook 1 — Intent Changed

Wakes `reviewer[bot]` to draft or revise (`vN+1`) an Intent Contract and assign the issue to `<OWNER_LOGIN>`.

- **GitHub webhook events:** `["issues", "issue_comment"]`
- **Coalesce key:** `intent-{{body.issue.number}}`
- **Filters (AND-all on two sub-hooks, or split into 1a / 1b if your filter engine requires single-event match):**

### 1a. Issue Opened or Edited

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "issues"},
  {"path": "body.action", "op": "in", "value": ["opened", "edited"]},
  {"path": "body.sender.login", "op": "in", "value": ["<OWNER_LOGIN>", "<PREFIX>-reporter[bot]"]},
  {"path": "body.issue.state", "op": "equals", "value": "open"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "no-agent"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "bot-found"}
]
```

### 1b. Maintainer Comment on Open Issue

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "issue_comment"},
  {"path": "body.action", "op": "equals", "value": "created"},
  {"path": "body.sender.login", "op": "equals", "value": "<OWNER_LOGIN>"},
  {"path": "body.issue.state", "op": "equals", "value": "open"},
  {"path": "body.issue.pull_request", "op": "notExists"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "no-agent"}
]
```

*Note:* `bot-found` issues are excluded from 1a so agent-filed follow-ups and self-reported bugs never self-trigger. If the maintainer comments on a `bot-found` issue (1b) or applies `go` (Webhook 2), the reconciler picks it up cleanly.

---

## Webhook 2 — Intent Authorized (`go`)

Wakes the reconciler when `<OWNER_LOGIN>` applies or removes `go`.

- **GitHub webhook events:** `["issues"]`
- **Coalesce key:** `go-{{body.issue.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "issues"},
  {"path": "body.action", "op": "in", "value": ["labeled", "unlabeled"]},
  {"path": "body.label.name", "op": "equals", "value": "go"},
  {"path": "body.sender.login", "op": "equals", "value": "<OWNER_LOGIN>"},
  {"path": "body.issue.state", "op": "equals", "value": "open"},
  {"path": "body.issue.labels[].name", "op": "notEquals", "value": "no-agent"}
]
```

*Security note for public repositories:* If an untrusted external user opens an issue, Webhook 1 ignores it. After inspecting the external issue, the maintainer either comments (1b) to draft a contract or applies `go` (Webhook 2). Because `builder[bot]` reads **only the frozen contract** drafted by `reviewer[bot]`—never the raw third-party issue body—prompt injection from public issues is blocked at the contract boundary.

---

## Webhook 3 — Evidence Ready (CI Completed on `agent/*`)

Replaces v1's `agent:review` label and long-lived PR watcher threads with native CI completion events.

- **GitHub webhook events:** `["workflow_run"]`
- **Coalesce key:** `ci-{{body.workflow_run.head_branch}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "workflow_run"},
  {"path": "body.action", "op": "equals", "value": "completed"},
  {"path": "body.workflow_run.head_branch", "op": "startsWith", "value": "agent/"},
  {"path": "body.workflow_run.event", "op": "in", "value": ["pull_request", "push"]}
]
```

*Reconciler behavior:* Look up the open `agent/*` PR matching `head_branch` and verify `head_sha` matches the PR's current `headRefOid`. If all required workflows on `head_sha` are still pending, emit `noop`. If any required workflow failed, `reviewer[bot]` posts a `CHANGES_REQUESTED` review citing the exact failing job/log (within the 3-round cap, else escalates). If all required workflows passed, check the `(git patch-id, contract_hash)` cache; on miss, run Blind Readback + Review Panel.

---

## Webhook 4 — Changes Requested

Wakes `builder[bot]` on the existing `agent/*` PR whenever either `reviewer[bot]` (from red CI or panel blockers) or `<OWNER_LOGIN>` submits a native `CHANGES_REQUESTED` review.

- **GitHub webhook events:** `["pull_request_review"]`
- **Coalesce key:** `pr-changes-{{body.pull_request.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "pull_request_review"},
  {"path": "body.action", "op": "equals", "value": "submitted"},
  {"path": "body.review.state", "op": "equals", "value": "changes_requested"},
  {"path": "body.sender.login", "op": "in", "value": ["<OWNER_LOGIN>", "<PREFIX>-reviewer[bot]"]},
  {"path": "body.pull_request.state", "op": "equals", "value": "open"},
  {"path": "body.pull_request.head.ref", "op": "startsWith", "value": "agent/"}
]
```

*Reconciler behavior:* Count builder fix rounds since `<OWNER_LOGIN>`'s last action (applying `go` or submitting a human review/comment). If rounds `< 3`, wake `builder[bot]` to fix verified blockers, re-run local gates, push to the same `agent/*` branch, and resolve addressed threads. If rounds `>= 3`, escalate to `<OWNER_LOGIN>` without auto-settling.

---

## Webhook 5 — Slot Free (PR Closed / Merged)

Releases the 1-active-PR slot when an `agent/*` PR closes.

- **GitHub webhook events:** `["pull_request"]`
- **Coalesce key:** `slot-free-{{body.pull_request.number}}`
- **Filters (AND-all):**

```json
[
  {"path": "headers.x-github-event", "op": "equals", "value": "pull_request"},
  {"path": "body.action", "op": "equals", "value": "closed"},
  {"path": "body.pull_request.head.ref", "op": "startsWith", "value": "agent/"}
]
```

*Reconciler behavior:*

- **Merged (`pull_request.merged == true`):** Scan open issues carrying `go` (without `no-agent` and with a fresh frozen Intent Contract where `contract.updated_at < go_applied_at`) and start the oldest eligible issue in the freed slot.
- **Closed unmerged (`pull_request.merged == false`):** Strip `go` from the linked issue via `reviewer[bot]` (so the rejected attempt does not silently restart), leave a brief note, and settle.

---

## Daily Reconciliation Sweep (Cron)

Webhooks can be dropped during host restarts, network blips, or GitHub delivery outages. Register one recurring cron task per repository (e.g., `17 6 * * *`, once daily) that runs the **exact same deterministic reconciler** with zero webhook payload:

1. Fetch all open `agent/*` PRs and all open issues lacking `no-agent` that either carry `go` or were recently updated by `<OWNER_LOGIN>` / `<PREFIX>-reporter[bot]`.
2. Reconcile any active `agent/*` PR first (missed CI completion, unaddressed `CHANGES_REQUESTED`, or approved Draft PR awaiting `builder[bot]` `pr ready`).
3. If no active `agent/*` PR exists, check whether an oldest eligible `go` issue is waiting and start it.
4. Check whether any open non-`bot-found` maintainer issue lacks a current Intent Contract and draft/revise it.
5. Emit `noop` and auto-settle if tracker state is already convergent.
