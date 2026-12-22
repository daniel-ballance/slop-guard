# T3 Code + GitHub Reference Implementation (Pipeline v2)

Concrete Part 2 setup guide accompanying [`PIPELINE.md`](../../PIPELINE.md) for running Pipeline v2 across GitHub repositories hosted on a single T3 Code machine connected via **T3 Connect**.

- **Webhooks (5 Signals / 6 T3 Tasks) + Daily Sweep:** [`webhooks.md`](./webhooks.md)
- **Deterministic State-Reconciler & Templates:** [`reconciler.md`](./reconciler.md)
- **Planned CLI Spec (`intent lint`/`check`, `pipeline doctor`):** [`../ROADMAP.md`](../ROADMAP.md)

---

## What Changed From Pipeline v1

Pipeline v2 removes v1's single-account and polling workarounds in favor of least-privilege GitHub App personas and native GitHub events:

| Deleted v1 Workaround | Pipeline v2 Replacement |
| :--- | :--- |
| Single-account `COMMENT`-only reviews (`HTTP 422` self-review block) | Separate `builder[bot]` and `reviewer[bot]` GitHub Apps issuing native `APPROVE` / `REQUEST_CHANGES` reviews |
| Verdict & workflow labels (`agent:review`, `agent:changes-requested`, `human:review`, `needs-decision`, `needs-info`) | Native GitHub events (`workflow_run.completed`, `pull_request_review`, PR review requests, issue assignment) + 3 labels (`go`, `no-agent`, `bot-found`) |
| SHA marker comments (`<!-- pr-review-panel:round=N sha=... -->`) | Canonical PR review state + `(git patch-id --verbatim, contract_sha256)` rebase-aware review cache |
| Long-lived `watch_pull_request(until="merged")` author threads | Event-driven stateless reconciler runs woken by webhooks + daily sweep |
| Thread-to-thread `t3_thread_send` handoffs | Tracker state as single source of truth; every run reads canonical GitHub state and auto-settles |

---

## 1. Three-Label Taxonomy

Create exactly three labels in each repository and delete retired v1 labels (`agent:implement`, `follow-up`, `self-reported`, `needs-decision`, `needs-info`, `agent:review`, `agent:changes-requested`, `human:review`):

```bash
REPO="<owner>/<repo>"
gh label create "go" --repo "$REPO" --color "0E8A16" --description "Maintainer authorizes building the frozen Intent Contract" --force
gh label create "no-agent" --repo "$REPO" --color "D93F0B" --description "Hard opt-out from agent automation" --force
gh label create "bot-found" --repo "$REPO" --color "5319E7" --description "Filed by an agent persona; suppressed from auto-contracting" --force
```

---

## 2. Three Least-Privilege GitHub App Personas (`tools/github-bots/`)

Never run pipeline automation under the maintainer's personal GitHub account. Provision three private GitHub Apps (`<prefix>-builder`, `<prefix>-reviewer`, `<prefix>-reporter`):

| Persona | GitHub App Permissions | Boundary & Responsibilities |
| :--- | :--- | :--- |
| **`reporter`** (`<prefix>-reporter[bot]`) | `issues: write`, `metadata: read` | Zero code or PR access. Files user-dictated issues from Capture threads and autonomous `bot-found` bugs. |
| **`builder`** (`<prefix>-builder[bot]`) | `contents: write`, `pull_requests: write`, `checks: read`, `actions: read`, `metadata: read` | **No `issues: write`** and **no `workflows: write`**. Pushes only to `agent/**`, opens/updates Draft PRs strictly from frozen Intent Contracts, fixes `CHANGES_REQUESTED`, and flips Draft → Ready after panel `APPROVE`. |
| **`reviewer`** (`<prefix>-reviewer[bot]`) | **`contents: read`**, `issues: write`, `pull_requests: write`, `checks: read`, `actions: read`, `metadata: read` | API-enforced read-only code access. Drafts Intent Contracts, runs Blind Readback + Review Panel, submits native `APPROVE` / `REQUEST_CHANGES` reviews, requests maintainer review, and files `bot-found` follow-ups. |

### Verified `builder[bot]` Draft → Ready Rule

Live verification on GitHub's GraphQL `markPullRequestReadyForReview` mutation established a hard permission boundary:

- `reviewer[bot]` (`contents: read`, `pull_requests: write`) **cannot** mark a Draft PR ready (`GraphQL: Resource not accessible by integration (markPullRequestReadyForReview)`), even though it **can** submit native `APPROVE` / `REQUEST_CHANGES` reviews and call `--add-reviewer <OWNER_LOGIN>`.
- `builder[bot]` (`contents: write`, `pull_requests: write`, PR author) **can** invoke `gh pr ready`.

**Pipeline v2 rule:** Keep `reviewer[bot]` at `contents: read`. Upon clean CI + panel approval:

1. `reviewer[bot]` submits `APPROVE` with the 6-line Intent Proof Card and requests maintainer review (`--add-reviewer <OWNER_LOGIN>`).
2. The coordinator invokes `builder[bot]` (`gh-bot-token --gh builder -- pr ready <N> --repo <owner/repo>`) to flip Draft → Ready.

---

## 3. Mobile-Friendly Tailscale MagicDNS Onboarding Wizard

Install the zero-dependency host helpers from `tools/github-bots/` (`stdlib` + `/usr/bin/openssl` only):

```bash
install -m 0755 tools/github-bots/gh-bot-token tools/github-bots/gh-bot-setup ~/.local/bin/
```

Run the temporary manifest wizard over your Tailscale tailnet so you can tap through GitHub App creation from desktop or phone:

1. **Start the wizard temporarily** (bound to your Tailscale IP with your MagicDNS hostname as `--callback-host`; never leave it running after setup):

   ```bash
   gh-bot-setup --prefix "<prefix>" \
     --bind "<tailscale-ip>" \
     --callback-host "<host>.<tailnet>.ts.net" \
     --port 8765
   ```

2. **Create and install from desktop or phone on the tailnet:** Open `http://<host>.<tailnet>.ts.net:8765/`, tap **Create** for each persona (`builder`, `reviewer`, `reporter`), then tap **Install** and grant access only to your selected repositories.

3. **Stop `gh-bot-setup` (`Ctrl+C`)**, then sync installation IDs and verify permissions and live short-lived token minting:

   ```bash
   gh-bot-setup --sync-installations && gh-bot-token --status --live
   ```

   Confirm `0700` on `~/.config/agent-bots` and `~/.cache/agent-bots`, `0600` on `bots.json` and `*.pem`, populated `installation_id` and `<id>+<slug>[bot]@users.noreply.github.com` git identities, and `live_token: OK`.

### Verified GitHub App Manifest & API Edge Cases

`tools/github-bots/gh-bot-setup` and `gh-bot-token` encode four live-verified GitHub behaviors (covered by regression tests in `tests/test_github_bots_regressions.py`):

- **`hook_attributes.url` is mandatory even when `active: false`:** GitHub rejects `{"active": false}` without a URL (`Error "url" wasn't supplied`). Always include a valid `https://` placeholder URL with `"active": false`.
- **CSRF `state` belongs on `<form action>`, never `manifest.redirect_url`:** Pass `?state=<nonce>` on `<form method="post" action="https://github.com/settings/apps/new?state=...">` and keep `manifest.redirect_url` query-free (`http://<host>:<port>/callback/<role>`).
- **`redirect_url` requires a hostname, not a raw IP:** GitHub rejects raw IP addresses with `redirect_url must be a valid URL`. Use `localhost` locally or a Tailscale MagicDNS hostname (`<host>.<tailnet>.ts.net`) over the tailnet.
- **`GET /users/<slug>[bot]` must be unauthenticated (or use an installation token):** Passing an App JWT returns `401 Bad credentials`. Both `gh-bot-setup --sync-installations` and `gh-bot-token --discover` call `/users/<slug>[bot]` unauthenticated.

---

## 4. Ambient Credential Isolation

Bot workers must never inherit or fall back to the human maintainer's personal GitHub credentials:

- **Automatic `GH_CONFIG_DIR` isolation:** `gh-bot-token --gh <persona> -- <args...>` spawns `gh` with a fresh temporary `GH_CONFIG_DIR`, sets `GH_TOKEN` to the short-lived installation token, and unsets `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, and `GITHUB_ENTERPRISE_TOKEN`.

- **Defense-in-depth for direct CLI invocations:** Any pipeline prompt or shell wrapper calling `gh` directly (rather than `gh-bot-token --gh`) must export an empty temporary `GH_CONFIG_DIR`, unset ambient token env vars, and pass a freshly minted persona token:

  ```bash
  tmp_gh=$(mktemp -d)
  trap 'rm -rf "$tmp_gh"' EXIT
  env -u GITHUB_TOKEN -u GH_ENTERPRISE_TOKEN -u GITHUB_ENTERPRISE_TOKEN \
    GH_CONFIG_DIR="$tmp_gh" GH_TOKEN="$(gh-bot-token builder)" \
    gh pr view 53 --repo owner/repo
  ```

- **Git identity, HTTPS-only & credential isolation:** Always use `gh-bot-token --git builder -- <args...>` against an **HTTPS `origin` remote** (`https://github.com/<owner>/<repo>.git`). `--git` configures an ephemeral credential helper scoped strictly to `github.com`, disables SSH transport (`-c core.sshCommand=false`, `GIT_SSH_COMMAND=false`, unsetting `GIT_SSH` and `SSH_AUTH_SOCK`) so SSH remotes fail closed instead of authenticating with the maintainer's personal SSH key, isolates `GH_CONFIG_DIR` to a temporary directory, strips ambient GitHub token env vars (`GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN`), and commits as `<slug>[bot]` (`<id>+<slug>[bot]@users.noreply.github.com`) without persisting tokens in `.git/config`.

- **Tooling & OS boundaries:** Do not expose personal T3 GitHub write tools or `t3_pending_request` to pipeline worker prompts. As the long-term OS boundary, run the T3 pipeline worker daemon under a dedicated Unix service user that has zero read access to the maintainer's `~/.config/gh`, SSH keys, or personal git credentials.

---

## 5. Repository Rulesets & Branch Protection

Enforce containment on GitHub itself so a compromised or buggy builder cannot bypass guardrails:

1. **Protect `main` (Admin-only & Human Merge Gate):**
   - Require pull requests before merging (no direct pushes to `main`; bypass restricted to repository admins only—never add `builder[bot]` or `reviewer[bot]`).
   - **Prevent `builder[bot]` self-merge & enforce human approval:** Enable **Require a pull request before merging** with at least 1 approving review, **Dismiss stale pull request approvals when new commits are pushed**, and **Require review from Code Owners** with a required catch-all `* @<OWNER_LOGIN>` entry in `CODEOWNERS` (human maintainers only—never bot accounts). Because every file is Code Owner-protected, `reviewer[bot]` is not a Code Owner, and `builder[bot]` cannot bypass the ruleset, `builder[bot]` (`contents: write` + `pull_requests: write`) cannot merge its own green PR even after `reviewer[bot]` posts `APPROVE`.
   - Require all CI status checks (including `slop-guard` static ratchet, verification evidence reconciliation, and test suites) to pass on the exact head commit.
   - Require conversation resolution and block force-pushes and branch deletion.
2. **Contain `builder[bot]` to `agent/**` (`~ALL` excluding `refs/heads/agent/**` and `~DEFAULT_BRANCH`):**
   - A ruleset targeting `agent/**` cannot block pushes to other branches. Instead, create a branch ruleset targeting **`~ALL`** with exclusions **`refs/heads/agent/**`** and **`~DEFAULT_BRANCH`**, enable **Restrict creations**, **Restrict updates**, and **Restrict deletions**, and allow bypass for **Repository admins only** (never `builder[bot]`). Excluding `~DEFAULT_BRANCH` lets normal human PR merges into `main` succeed without admin bypass (`main` is already protected by Ruleset 1), while GitHub rejects any `builder[bot]` branch creation, push, or deletion outside `agent/**`.
   - Because `builder[bot]` also lacks `workflows: write`, GitHub rejects any push touching `.github/workflows/**` even on `agent/**`.
3. **Protect all paths & guardrails with enforced catch-all `CODEOWNERS`:**
   - **Require `* @<OWNER_LOGIN>` in `CODEOWNERS`** (human maintainers only—never bot accounts). Do not rely on partial path rules alone: any file not matched by `CODEOWNERS` skips Code Owner review, which would allow `builder[bot]` to merge its own PR after `reviewer[bot]` posts `APPROVE`.
   - You may optionally add explicit path ownership lines (e.g., `.github/**`, `pyproject.toml`, `tach.toml`, `slop-guard.toml`, `verification/**`, `CODEOWNERS`) alongside `* @<OWNER_LOGIN>`, never instead of it.
   - `CODEOWNERS` alone only *requests* review; enforcement requires **Require review from Code Owners** enabled in the `main` ruleset above.

---

## 6. Hybrid Mobile Cockpit in T3 Code

Pipeline v2 is designed for 30-second mobile triage and review in T3 Code over **T3 Connect** (`t3 up --connect --no-lan` so the local daemon never listens on LAN interfaces):

| T3 Surface | What Lands There | Maintainer Action |
| :--- | :--- | :--- |
| **T3 Issues → `Assigned to me`** | Concise `<=90`-word **Intent Contracts** drafted by `reviewer[bot]` | Skim `Will do` / `Won't do` / `I'm assuming`; apply **`go`** to authorize build, or reply by voice to adjust (`vN+1`). |
| **T3 Inbox** | Active clarifying questions, max-round (`>=3`) escalations, and optional pinned per-repo **Capture** threads | Answer escalations with structured choices or voice; dictate 15-second bug/feature captures into a pinned Capture thread so `reporter[bot]` files clean issues. |
| **T3 Pull Requests → `PRs Requesting My Review`** | CI-green, panel-approved, Ready PRs authored by `builder[bot]` | Read the 6-line **Intent Proof Card** (with Blind Readback), step through the generated **PR Guide / Review Tour**, inspect CI **Artifacts**, then merge (or submit `CHANGES_REQUESTED`). |

---

## 7. Cross-Model Roster (Py ACP on T3 Code)

Delegate roles via `delegate_task` (`isolation: "shared"` inside the thread's worktree) after calling `orchestrator_capabilities` once per thread. Separating models across drafting, building, blind readback, and auditing eliminates correlated blind spots:

| Signal / Role | Bot Persona | Suggested Model Family | Access |
| :--- | :--- | :--- | :--- |
| **Intent Contract Drafter** | `reviewer[bot]` | Claude / Codex (`high`) | Read-only repo + issue write |
| **Builder** | `builder[bot]` | Gemini (`high`) | Worktree write + `agent/**` push + Draft PR |
| **Blind Readback Reviewer** | `reviewer[bot]` | Claude (`high`, fresh context) | Read-only diff only (no PR text, no contract) |
| **Panel Reviewer A (Architecture & Security)** | `reviewer[bot]` | Codex (`high`, parallel) | Read-only detached PR checkout |
| **Panel Reviewer B (Tests & Edge Cases)** | `reviewer[bot]` | Claude (`high`, parallel) | Read-only detached PR checkout |
| **Panel Coordinator / Judge** | `reviewer[bot]` | Gemini (`high`) | Read-only checkout; synthesizes Proof Card & verdict |

---

## 8. Thin Repo-Local Skill Layer

Keep per-repository instructions thin in `.agents/skills/github-issue-pipeline/SKILL.md`. Link back to `PIPELINE.md` and `pipelines/t3-github/` for shared architecture and mechanics, and store **only repository-specific facts** locally:

```markdown
# <repo> Pipeline Facts

Follow `PIPELINE.md` and `pipelines/t3-github/` for invariants, reconciler logic,
Intent Contract format, Blind Readback, and bot credential isolation.

- **CI workflow path:** `.github/workflows/ci.yml`
- **Local verification commands:**
  - `uv sync --locked && uv run --locked ruff check . && uv run --locked ruff format --check .`
  - `uv run --locked ty check && uv run --locked tach check && uv run --locked slop-guard check .`
  - `uv run --locked pytest`
- **Protected paths (CODEOWNERS / require explicit contract approval):**
  - `.github/workflows/**`, `pyproject.toml`, `tach.toml`, `verification/**`
- **Always-allowed doc/test paths:** `docs/**`, `tests/**`
```
