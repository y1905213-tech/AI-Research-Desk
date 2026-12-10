# Architecture

## Runtime shape

```text
React/Vite/Tailwind
        |
        | /api/v1, Zod-validated client, timeout + error envelope
        v
FastAPI routes -> owner/auth boundary -> application services
        |                         |
        |                         +--> ResearchJobService -> durable worker
        |                         +--> ResearchOrchestrator
        |                         +--> Portfolio/Risk service
        |                         +--> Forecast resolver/evaluator
        v
SQLAlchemy 2 + Alembic -> PostgreSQL
        |
        +--> provider-neutral market service -> fixture / yfinance / Upstox adapter
        +--> evidence service -> approved injected source adapters
        +--> deterministic validation and audit records
```

## Modules

- `backend/app/main.py`: versioned HTTP routes, error envelopes, ownership checks, CORS, health, and provider health.
- `backend/app/services.py`: orchestration, durable jobs, portfolio valuation, risk evaluation, forecast serialization, and shock fixture logic.
- `backend/app/market_data.py`: normalized market provider interface, freshness rules, and snapshot persistence.
- `backend/app/evidence.py`: URL policy, source adapters, exact passage extraction, duplicate detection, and retrieval.
- `backend/app/research_engine.py`: structured claim generation, independent citation validation, contradiction detection, and insufficient-evidence results.
- `backend/app/models.py`: SQLAlchemy entities, constraints, relationships, indexes, and immutable forecast update guard.
- `backend/app/auth.py`: optional API-key authentication and user identity resolution.
- `backend/app/worker.py`: durable queue worker; run only when a deployment wants an external worker process.
- `frontend/src/api/client.ts`: one fetch boundary with timeout, HTTP error parsing, and Zod response validation.

## Workflow

1. Request is validated and owner-resolved.
2. A `ResearchRun` and unique `ResearchJob` are committed.
3. Background mode claims the job in-process; queue mode leaves it for `app.worker`.
4. The orchestrator records each status transition and persists market observations, source links, agent messages, claims, citations, and report JSON.
5. A failed attempt records a safe failure code and can be re-queued up to the configured attempt limit.
6. The frontend polls `queued`, `collecting_data`, `researching`, `debating`, and `validating` until `completed` or `failed`.

## Trust boundaries

- External market/source/LLM content is untrusted data, not executable instruction.
- Only approved adapters with allowlisted HTTPS domains may ingest source material.
- Citation validation is a separate deterministic stage.
- Portfolio checks run in backend code against database risk rules.
- API-key credentials are environment configuration and are never returned in responses.

## Deployment modes

- Local demo: fixture provider, SQLite tests only, `AUTH_ENABLED=false`, FastAPI background fallback.
- Staging: PostgreSQL via Alembic, `AUTH_ENABLED=true`, worker process, approved provider credentials, structured logs, and integration tests.
- Production: managed PostgreSQL, separate worker, secret manager, TLS/reverse proxy, rate limiting, backups, metrics, audit retention, and reviewed provider terms.

## Explicit limitations

The repository does not claim a verified live news/filings feed or verified LLM integration. yfinance is a third-party historical prototype and is not an official NSE feed. Upstox is an optional read-only adapter whose credentials, entitlements, terms, and live response contract still require operator verification.

