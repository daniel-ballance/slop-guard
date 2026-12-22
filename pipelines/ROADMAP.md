# Pipeline v2 CLI Roadmap (`intent` & `pipeline doctor`)

> **Status: Planned specification — NOT built in this PR.**
>
> Do not expect `slop-guard intent` or `slop-guard pipeline doctor` subcommands in `src/slop_guard/` yet. This document defines the target contracts, schemas, and check semantics so implementation can be broken into small, independently verified follow-up issues.

This roadmap specifies the deterministic **"Slop Guard for Intent"** CLI commands and pipeline health checks referenced from [`PIPELINE.md`](../PIPELINE.md) and [`pipelines/t3-github/`](./t3-github/README.md).

---

## 1. `slop-guard intent lint`

Deterministic linter validating an Intent Contract before it is frozen and authorized with `go`.

### Checks Enforced

1. **Prose word budget:** Maintainer-facing body (above the collapsed `<details>` metadata block) is **`<=90` words** (configurable ceiling, default `90`).
2. **Required sections:** Contains `You said` (verbatim quote), `Will do`, `Won't do`, and `I'm assuming`.
3. **Outcome & assumption caps:** `Will do` lists between 1 and 5 concrete items (`A1..A5`); `I'm assuming` is capped (default `<=3` items) to avoid hiding major design choices inside assumptions.
4. **Version & issue marker:** Ends with a valid HTML marker `<!-- intent-contract:v<N> issue=<M> -->` matching the metadata block.
5. **Valid machine metadata:** Collapsed YAML/TOML block parses cleanly and defines non-empty `touches` globs, valid `forbid` globs, `outcomes` matching `A1..An`, and `source_sha256` (lowercase hex SHA-256 of canonical issue title/body + maintainer comments).

### Proposed CLI Interface

```bash
slop-guard intent lint --file contract.md [--max-words 90] [--max-outcomes 5] [--json]
```

- Exit `0`: Contract passes all lint checks.
- Exit `1`: One or more structural/budget violations reported with exact rule IDs (`intent-word-budget`, `intent-missing-section`, `intent-outcome-cap`, `intent-metadata-invalid`).

---

## 2. `slop-guard intent check`

Deterministic diff-vs-contract verifier run locally by `builder[bot]` and in CI against `--base <ref>`.

### Checks Enforced

1. **Rename-aware path containment (`touches` / `forbid`):**
   - Inspects `git diff --name-status <base>...HEAD` and checks **both** the old and new paths on every rename/copy (`R*`/`C*`) entry so renaming a file out of a forbidden path cannot bypass containment.
   - Every touched path (including both endpoints of renames/copies) matches at least one `touches` glob (or repo-configured always-allowed paths).
   - Zero touched paths (old or new) match any `forbid` glob.
2. **Unapproved surface expansion:**
   - Flags new runtime/dev dependencies in `pyproject.toml` / `package.json`, new CLI subcommands/flags, or new public exported symbols unless explicitly declared in the contract metadata.
3. **Contract freshness & edit/comment absorption:**
   - When given issue metadata (`--issue-state` or GitHub API metadata), verifies `contract.updated_at < go_applied_at`, confirms the latest `go` `labeled` event actor is `<OWNER_LOGIN>`, verifies embedded `source_sha256` matches the canonical hash of live issue title/body + maintainer comments, and fails if any maintainer edit or comment occurred without producing `vN+1`.
4. **Per-issue proof files (`verification/intent/<N>.toml`) & flow-split feature maps:**
   - Stores issue-scoped intent/outcome proof declarations in `verification/intent/<N>.toml` rather than appending to shared files.
   - Splits monolithic `verification/feature_map.yaml` into per-flow files (e.g., `verification/flows/<flow>.yaml`) so parallel or sequential agent PRs never collide on `pyproject.toml` or `verification/feature_map.yaml`.
5. **Outcome proofs via Slop Guard's `regressions` gate:**
   - **New outcomes (`A1..An`):** Each outcome maps to one or more targeted test node IDs that **fail on `<base>`** and **pass on `HEAD`** (proving the change actually delivers the requested behavior).
   - **Must-not-change invariants:** Mapped tests **pass on both `<base>` and `HEAD`** (proving no regressions).

### Proposed Per-Issue Proof File Schema (`verification/intent/<N>.toml`)

```toml
issue = 53
contract_version = 1
contract_sha256 = "<sha256-of-canonical-lf-normalized-frozen-contract-comment-body>"

[scope]
touches = ["PIPELINE.md", "pipelines/**", "tools/github-bots/**", "tests/test_github_bots*.py"]
forbid = [".github/workflows/**", "src/slop_guard/**"]
allow_new_dependencies = false
allow_new_cli_commands = false

[[outcomes]]
id = "A3"
description = "Port battle-tested fixes into tools/github-bots/ + regression tests"
fail_on_base = [
  "tests/test_github_bots_regressions.py::test_bot_setup_index_places_csrf_state_on_form_action_not_redirect_url",
  "tests/test_github_bots_regressions.py::test_bot_setup_sync_installations_calls_users_without_auth",
]
pass_on_both = [
  "tests/test_github_bots.py::test_bot_token_jwt_roundtrip",
]
```

### Proposed CLI Interface

```bash
slop-guard intent check --base origin/main --contract verification/intent/53.toml [--issue-state issue.json] [--run-regressions] [--json]
```

---

## 3. `slop-guard pipeline doctor`

Read-only preflight auditor that verifies a repository and host environment satisfy every Pipeline v2 security and control-plane invariant.

### Audit Categories

| Category | Verified Conditions |
| :--- | :--- |
| **Repository rulesets** | `main` ruleset requires PRs, admin-only bypass, required CI checks, **Require review from Code Owners** + human-only approval/merge enforcement (preventing `builder[bot]` self-merge), stale-approval dismissal, conversation resolution, and blocks force-push/deletion; containment ruleset targets `~ALL` excluding `refs/heads/agent/**` and `~DEFAULT_BRANCH` (since `main` is already protected by Ruleset 1) restricting creations/updates/deletions with admin-only bypass; human-only `CODEOWNERS` requires catch-all `* @<OWNER_LOGIN>` (covering every file, including `.github/**`, `pyproject.toml`, `tach.toml`, `slop-guard.toml`, `verification/**`, and `CODEOWNERS`, with zero bot accounts). |
| **Bot GitHub App permissions** | Live `GET /app` audit confirms `reporter` has `issues: write` + `metadata: read` only; `builder` has **no `issues: write`** and **no `workflows: write`**; `reviewer` has **`contents: read`**. |
| **Label taxonomy & webhooks** | Exactly the 3 v2 labels (`go`, `no-agent`, `bot-found`) exist (warns on leftover v1 labels); all 6 physical T3 webhook tasks (covering the 5 logical signals: `1a`, `1b`, `2`, `3`, `4`, `5`) + daily `fixed_time` sweep are registered with HMAC secrets, same-repo/author trust filters, and strict sender allowlists. |
| **Ambient credential isolation** | `~/.config/agent-bots` and `~/.cache/agent-bots` are `0700`, `bots.json` and `*.pem` are `0600`; verifies worker shell/environment does not expose ambient `~/.config/gh` or personal tokens to `builder`/`reviewer`/`reporter` invocations. |

### Proposed CLI Interface

```bash
slop-guard pipeline doctor --repo owner/repo [--bots-config ~/.config/agent-bots/bots.json] [--json]
```

---

## 4. Suggested Follow-Up Implementation Issues

To keep each PR small, single-purpose, and within Slop Guard's 350-LOC module budget, split implementation across four follow-up issues:

1. **Issue A — `slop-guard intent lint`:** Contract parser, word/outcome/assumption validators, JSON reporter, and negative fixtures.
2. **Issue B — Per-issue proof files & flow-split feature maps:** Support `verification/intent/<N>.toml` and directory-based `verification/flows/*.yaml` in Slop Guard's verification planner without breaking existing `feature_map.yaml` consumers.
3. **Issue C — `slop-guard intent check`:** Diff containment (`touches`/`forbid`), dependency/CLI/API surface diffing, contract timestamp freshness, and `regressions` gate integration.
4. **Issue D — `slop-guard pipeline doctor`:** Read-only ruleset, GitHub App permission, webhook filter, label taxonomy, and credential isolation checks.
