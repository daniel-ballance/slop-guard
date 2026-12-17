# AGENTS.md — refsvc-ts

TypeScript 7 + Node.js 26 + React 19 reference service consuming isolated `slop-guard-ts`.

## Architecture

* `src/domain/` — Pure immutable order state machine, pricing, and port interfaces (zero I/O, zero ambient globals).
* `src/db/` — Direct `node:sqlite` repository with explicit SQL migrations in `migrations/` and atomic CAS transitions.
* `src/clients/` — Outbound `fetch` client with mandatory `AbortSignal.timeout()`.
* `src/services/` — Use-case orchestration with OpenTelemetry spans and scrubbed structured logging.
* `src/interfaces/{api,cli,ui}/` — Hono 5 API, CLI, and React 19 + Vite 8 + React Compiler UI (zero raw `useEffect` in components).
* `src/bootstrap/` — Single composition root wiring concrete dependencies and graceful shutdown.
* `src/_shims/` — Quarantined compatibility metadata with lockfile-checked retirement triggers.

## Verification

```bash
pnpm install --frozen-lockfile
pnpm run check          # Tier 1/2 static + unit/property/integration/UI tests + JUnit gate
pnpm run check:live     # Full live verification (HTTP + CAS + restart + OTLP + Playwright/CDP/axe + tmux)
pnpm run mutate         # Tier 3 domain mutation testing (Stryker 10)
```
