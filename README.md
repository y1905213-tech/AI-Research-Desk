# AI Research Desk — Signal in the Noise

This folder contains a working local vertical slice of the AI Research Desk. It is an educational research and decision-support system, not a broker or financial adviser.

The application currently runs with clearly labelled synthetic fixture providers. The frontend does not contain company, price, forecast, or portfolio mock data: it calls the FastAPI backend through the centralized API client. External market/news/filings integrations are not claimed as verified.

## Project layout

- `backend/` — FastAPI, Pydantic, SQLAlchemy, PostgreSQL/psycopg, Alembic migrations, fixture providers, orchestration service, and API tests.
- `frontend/` — React, TypeScript, Vite, Tailwind CSS, Recharts, Zod-validated API client.
- `docs/` — SRS, architecture, API, database, and roadmap documents kept consistent with the implementation.
- `.env.example` — safe configuration names only.
- `docs/DEPLOYMENT.md` — production architecture, configuration, migrations, backups, security, deployment, and rollback runbook.
- `docs/HEALTH_CHECKS.md` — liveness, readiness, provider, and incident interpretation.

## Production deployment

The repository includes production image definitions and a reference Compose deployment in `docker-compose.production.yml`. Production has not been deployed or verified from this repository; use the operator runbook in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) with a managed PostgreSQL instance, secret manager, TLS edge, approved provider credentials, and monitoring.

## Backend setup

PowerShell (the backend defaults to PostgreSQL):

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk"
Copy-Item .env.example .env -Force
docker compose up -d postgres

cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk\backend"
Copy-Item ..\.env.example .env -Force
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

The application intentionally does not create production tables automatically; Alembic owns schema changes. If Docker is not installed, use the included Windows runtime below or point `DATABASE_URL` at an existing PostgreSQL instance.

If Docker is not installed, the included local runtime can be started with:

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk"
.\scripts\start-local-postgres.ps1
```

This uses the installed PostgreSQL binaries with data stored outside the project under `%LOCALAPPDATA%\AI Research Desk\postgres-data`. Stop it with `.\scripts\stop-local-postgres.ps1` when finished.

Health check: `http://localhost:8000/api/health` or `http://localhost:8000/api/v1/health`

Fast Windows demo launcher, after the one-time backend/frontend dependency setup:

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk"
.\scripts\start-local.ps1
```

Use `.\scripts\start-local.ps1 -UseDocker` when Docker Desktop should provide PostgreSQL.

Research API:

- `POST /api/research`
- `GET /api/research/{id}`
- `GET /api/research/{id}/debate`
- `GET /api/research/{id}/citations`
- `GET /api/v1/research/{id}/evidence`
- `GET /api/v1/forecasts/evaluation/summary`
- `GET /api/v1/provider-health`
- `GET /api/v1/metrics`

Market data API:

- `GET /api/v1/market/{symbol}/history` — normalized historical snapshots.
- `GET /api/v1/market/{symbol}/latest` — one latest provider snapshot, or an explicit unavailable error.

The provider-neutral service is implemented in `backend/app/market_data.py`. The default `MARKET_DATA_PROVIDER=fixture` is deterministic synthetic data for local development. Set `MARKET_DATA_PROVIDER=yfinance` to use the historical prototype; yfinance is explicitly labelled as a third-party historical source and is not treated as an official NSE feed. The optional `MARKET_DATA_PROVIDER=upstox` adapter requires an access token and an environment-provided symbol-to-instrument-key map, only reads quotes, and never submits trades.

Every normalized snapshot stores price, UTC timestamp, currency, source provider, data type, freshness, delay, provider reference, volume when available, and limitations. Provider errors, empty results, rate limits, and stale data are surfaced; the service never substitutes an old snapshot for a missing latest quote.

## Evidence and citation engine

The reusable evidence service is implemented in `backend/app/evidence.py`, with structured research and independent citation validation in `backend/app/research_engine.py`.

- Approved source boundaries: `CompanyFilingAdapter`, `OfficialExchangeAnnouncementAdapter`, `FinancialNewsAdapter`, and `CompanyFinancialReportAdapter` accept injected API/feed fetchers and approved host allowlists. They do not scrape or bypass access controls.
- `SourceDocument` preserves title, publisher, URL, publication time, retrieval time, document type, content hash, extracted text, and credibility metadata.
- `EvidencePassage` preserves exact source substrings and stores the source timestamp, location, extraction method, content hash, and an explicit untrusted-content marker.
- Duplicate documents are detected by SHA-256 content hash. Missing publication times and unsafe URLs are rejected.
- Documents, passages, and all research-context evidence can be retrieved through `/api/v1/evidence/documents/{id}`, `/api/v1/evidence/passages/{id}`, and `/api/v1/research/{id}/evidence`.
- The research engine never creates a citation for an unknown evidence ID. It separately flags unsupported, invalid, and contradictory claims and returns an explicit insufficient-evidence result when appropriate.

Example request:

```json
{
  "stock_symbol": "RELIANCE",
  "benchmark": "NIFTY_50",
  "horizon_days": 90,
  "research_config": {"language": "simple"},
  "idempotency_key": "demo-research-001"
}
```

## Frontend setup

Open a second PowerShell window:

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk\frontend"
Copy-Item .env.example .env -ErrorAction SilentlyContinue
npm install
npm run dev
```

Open `http://localhost:5173`.

The frontend defaults to `/api/v1` and Vite proxies `/api` to `http://localhost:8000`. To use a different backend, set `VITE_API_BASE_URL`, for example:

```text
VITE_API_BASE_URL=http://localhost:8000/api/v1
```

For a local frontend environment file, run `Copy-Item .env.example .env` from the `frontend` directory.

The research workflow is durable: `RESEARCH_EXECUTION_MODE=background` uses a local background fallback, while `RESEARCH_EXECUTION_MODE=queue` leaves jobs for a worker. Run one queued job with `python -m app.worker --once`, or run the worker loop with `python -m app.worker`. The backend server is not started by repository checks.

To enable owner-scoped API-key authentication for a non-local deployment, set `AUTH_ENABLED=true` and configure `API_KEYS_JSON` with a JSON object such as `{"alice":"use-a-secret-manager-value"}`; send the matching value as `X-API-Key`.

## Tests and build

From the project root, the complete local verification flow is also available as:

```powershell
.\scripts\verify.ps1
```

It runs backend tests, offline migration validation, frontend tests, and the production build. The same checks plus Python and JavaScript dependency audits run in `.github/workflows/ci.yml`.

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk\backend"
pytest

cd ..\frontend
npm run build
npm test
```

The backend test suite covers PostgreSQL-compatible connection/session wiring through an isolated SQLite test database, health/search, invalid symbols and horizons, research status/orchestration, durable jobs, explicit debate stages, citation receipts, idempotency, safe failure transitions, evidence isolation, forecast scoring and immutability, owner authentication, portfolio risk rules, shock tests, security headers, metrics, and provider boundaries. The frontend API client validates response shapes with Zod and handles timeout, network, HTTP, request IDs, structured error details, empty, and invalid-response states.

Browser workflow verification:

```powershell
npx playwright install chromium
npm run test:e2e
```

## Current limitations

- Data is synthetic fixture data and is labelled throughout the UI and API.
- No external market, news, filings, LLM, broker, or real-trading integration is configured.
- The optional Upstox adapter is not verified against a user account in this environment. Review provider API terms, exchange entitlements, rate limits, and permitted use before production use.
- Tests use in-memory SQLite only for isolation; runtime configuration defaults to PostgreSQL.
- Agent outputs are deterministic fixture outputs, not live model calls.
- The browser test uses controlled API responses for the React interaction contract; backend and PostgreSQL behavior are verified separately.
- Mock research stores fixture-only source/citation records and may publish a clearly labelled synthetic forecast when validated evidence clears the confidence gate; it never claims to be a live market prediction.
- The local PostgreSQL runtime and Alembic migrations have been exercised successfully on Windows. Production deployments still require managed PostgreSQL, backups, monitoring, and a restore drill.
