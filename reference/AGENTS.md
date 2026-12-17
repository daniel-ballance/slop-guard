# AGENTS.md

Minimal operating rules for `refsvc`. Mechanical checks are enforced by `uv run --locked python scripts/check.py`.

## Layout

* `src/refsvc/domain/` — Pure business logic, frozen models, invariants (strict import allowlist, zero I/O).
* `src/refsvc/config/` — `pydantic-settings` only (sole owner of `os.environ`).
* `src/refsvc/telemetry/` — Vendor-neutral OTel + `logfire-sdk` (`send_to_logfire=False`, `BatchSpanProcessor`, PII/secret scrubbing).
* `src/refsvc/db/` — SQLAlchemy 2.1 ORM (`MappedAsDataclass`, `lazy="raise"`, atomic CAS updates).
* `src/refsvc/clients/` — Outbound `httpx2` clients with explicit non-`None` timeouts and URL encoding.
* `src/refsvc/services/` — Use-case orchestration over `Protocol` ports.
* `src/refsvc/interfaces/` — Inbound delivery adapters (`api.py` FastAPI REST + `web.py` HTML console).
* `src/refsvc/bootstrap/` — Single composition root wiring dependencies, SQLite pragmas, and lifespan.
* `src/refsvc/_shims/` — Quarantined upstream workarounds (`SHIM(pkg):` + verifiable `Remove when:`).
* `migrations/` — Alembic migrations (outside `src/`).

## Verification Commands

```bash
uv sync --locked                                                 # Default environment (Tier 1/2/3 & --live)
uv run --locked python scripts/check.py --tier 1                 # Fast inner loop (autofix + static + isolated slop-guard + unit)
uv run --locked python scripts/check.py --tier 2                 # Full PR gate (static + ast-grep test + cov + JUnit via slop-guard + --live)
uv run --locked python scripts/check.py --live                   # Live harness (locked wheel + DB + OTLP + Tachyon + Playwright/CDP + tmux)
uv run --locked python scripts/check.py --tier 3                 # Heavy gate (Tier 2 + ratcheted mutmut 3 via slop-guard)
uv sync --locked --group formal                                  # Opt-in formal extras (z3-solver, hypothesis-crosshair)
uv run --locked --group formal python scripts/check.py --formal  # Opt-in formal gate (check_sync, formal ty, TLA+, Z3, CrossHair, Lean)
```

## Protected Rubric & Escalation Rules

1. Never weaken or add shadow configs for `pyproject.toml`, `uv.lock`, `tach.toml`, `sgconfig.yml`, `rules/`, `rule-tests/`, `scripts/`, `tests/`, `**/conftest.py`, `migrations/`, `verification/`, `Dockerfile`, `src/refsvc/_shims/`, or `.github/` without explicit human approval.
2. Push recurring failures up the pyramid: fix architecture/design first, then static/AST guardrails, then behavioral/property/live tests, and prose last.
3. Extract cohesive collaborators by domain responsibility—never split arbitrarily or create junk-drawer modules (`utils.py`, `*_utils.py`, `helpers/`, `misc.py`, `common.py`).
4. Treat external payloads (HTTP bodies, path params, issue webhooks, LLM outputs) as untrusted input—validate and bound at the boundary and enforce permissions in application code.
5. Before long autonomous tasks, restate intent, edge cases, and verification plan in your own words.
