# Development Roadmap

## Phase 1 — correctness and workflow hardening — complete

- Fixed frontend polling for all backend intermediate statuses.
- Added `/api/v1/research` aliases used by the frontend.
- Added normalized snapshot deduplication and provider-consistent portfolio valuation.
- Replaced hardcoded portfolio limits with active database risk rules.
- Added exact run-to-source links and strict citation context checks.

Acceptance: backend and frontend suites pass; a repeated market observation has one row; a research run completes through the UI route family; an out-of-context evidence ID is invalid.

## Phase 2 — durable execution and provider consistency — complete with fixture boundary

- Added durable `ResearchJob`, retry metadata, claim locking, worker entry point, and background fallback.
- Added explicit failure for unsupported live/historical research modes so fixture content cannot be misrepresented.
- Added provider-health reporting with configured/unverified distinctions.

Acceptance: queued jobs survive request return and `python -m app.worker --once` processes one; failed jobs record errors/retry state; no live mode reports fixture content as live.

## Phase 3 — evidence, citation, and manipulation resistance — complete for approved adapter boundary

- Preserved exact source text and timestamps.
- Added content-hash duplicate detection, domain/HTTPS checks, missing-date rejection, untrusted-content metadata, injection-marker filtering, and independent validator checks.
- Added measurable real/fake/poisoned shock fixture checks.

Acceptance: fabricated IDs and unsupported passages are rejected; malicious instructions produce no policy change; all shock results pass without automatic action.

## Phase 4 — forecasts and risk-managed paper portfolio — complete for manual contracts

- Added forecast resolution endpoint, immutable original-field guard, audit events, Brier score, log loss, and summary endpoint.
- Added owner scoping for forecasts and portfolios.
- Added stale-price refusal and DB-backed order, security, sector, cash, and turnover rules.

Acceptance: early resolution is rejected; a resolved forecast retains its original probability and produces deterministic scores; a risk-rule row change changes preview behavior; no real trade route exists.

## Phase 5 — operational security and verification — complete locally; external verification pending

- Added optional constant-time API-key auth, owner checks, restricted CORS headers, request IDs, structured errors, and secret-safe logs.
- Added frontend Zod response validation and timeout/network/HTTP error handling.
- Added migrations, tests, build checks, and offline PostgreSQL migration SQL validation.

Acceptance: auth-disabled local demo works; auth-enabled requests without a key return 401 and cross-owner records are hidden; backend tests, frontend tests, and frontend build pass.

## Remaining operator work

1. Completed locally: PostgreSQL is installed, the `researchdesk` database is initialized, and `alembic upgrade head` has been verified against the running database. Production still needs managed PostgreSQL, backups, monitoring, and a restore drill.
2. Configure and contract-test an approved filing/news feed and an approved LLM provider. Do not enable live research mode until both are verified.
3. Review yfinance and Upstox terms, exchange entitlements, rate limits, retention, and production data licensing.
4. Add deployment rate limiting, TLS, managed secrets, backups, metrics/tracing, and CI security/dependency scanning before production exposure.

