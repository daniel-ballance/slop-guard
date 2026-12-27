# AGENTS.md

Minimal operating rules for `slop-guard` itself.

## Layout

- `bin/guard` and `src/slop_guard/adoption/` — pinned launcher, capability catalogue, project setup and verification coordination. See `ADOPTION.md`.
- `src/slop_guard/` — Python 3.12+ guardrail engine, differential ratchet, test gates, initializer, doctor, and CLI (dogfooded against its own 350-LOC & zero-`#`-comment rules).
- `tests/` — Python unit, bypass-probe, git-ratchet, CLI, and self-dogfood suites.
- `ts/` — TypeScript + optional React 19 + Svelte `<script lang="ts">` guardrail engine (`oxc-parser`), differential ratchet, JUnit/Stryker gates, and CLI (dogfooded against its own 350-LOC & zero-comment rules).
- `action.yml` and `ts/action.yml` — Composite GitHub Actions running isolated from the target repository's dependency graph.
- `skills/slop-guard-adopt/` and `skills/slop-guard-adopt-ts/` — Thin opt-in adoption skills.
- `skills/slop-guard-setup/` — Method for turning escaped bugs into checks, with the `replay.py` proof script. Works without the scanner.
- `PIPELINE.md` — How a labelled GitHub issue becomes a reviewed pull request: the T3 Code tasks and prompts, GitHub settings and bot accounts.
- `tools/github-bots/` — Zero-dependency GitHub App persona helpers (`gh-bot-token`, `gh-bot-setup`, `bots.example.json`) used by `PIPELINE.md`.
- `reference/` — Full Python 3.15 service exemplar (`refsvc`) consuming `slop-guard`.
- `reference-ts/` — Full TypeScript 7 / React 19 service exemplar (`refsvc-ts`) consuming `slop-guard-ts`.

## Verification Commands

```bash
# Python engine + Markdown docs
uv sync --locked
uv run --locked ruff check . && uv run --locked ruff format --check .
uv run --locked ty check && uv run --locked tach check && uv run --locked tach check-external
uv run --locked slop-guard check .
uv run --locked vulture src --min-confidence 85
uv run --locked rumdl check README.md ADOPTION.md ADAPTERS.md VERIFICATION.md PIPELINE.md skills/slop-guard-adopt/references/*.md AGENTS.md CONCEPT.md SPEC_PYTHON.md SPEC_TYPESCRIPT.md skills/slop-guard-adopt/SKILL.md skills/slop-guard-adopt-ts/SKILL.md skills/slop-guard-setup/SKILL.md skills/slop-guard-setup/references/*.md
uv run --locked pytest

# TypeScript engine
cd ts && pnpm run check

# TypeScript reference service
cd reference-ts && node scripts/check.ts --live --mutate --formal
```

## Principles

1. Keep `src/slop_guard/` strictly Python 3.12+ compatible with minimal dependencies (`packaging` only in core).
2. Keep `ts/` self-contained with zero runtime install scripts and 100% self-dogfooding compliance.
3. Every guardrail bypass discovered in review becomes a permanent negative fixture in `tests/` or `ts/tests/`.
4. Never grandfather parse errors, symlinks, shadow configs, embedded git dirs, tracked gitignored files, test-collection tampering, expired shims, or expired waivers in the differential ratchet.
5. Guardrail/policy changes are reviewed once at PR merge time (`CODEOWNERS` + semantic policy-weakening notices), never gated behind local interactive CLI approval files.
