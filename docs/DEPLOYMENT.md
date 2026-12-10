# AI Research Desk deployment runbook

This document describes how to run the existing application in local, staging, and production environments. It does not claim that a production deployment has been completed. Production remains an operator-owned activity because it requires a managed database, real provider credentials, a secret manager, a TLS certificate, and an approved hosting account.

## Runtime architecture

```text
Browser
  |
HTTPS reverse proxy / load balancer
  |
Frontend nginx (static React + /api rate limit + reverse proxy)
  |                         |
  |                         +--> FastAPI backend (stateless API)
  |                                      |
  |                                      +--> PostgreSQL
  |                                      +--> provider adapters
  |
  +--> separate durable research worker --> PostgreSQL job queue
```

The repository contains a production-oriented Compose reference in `docker-compose.production.yml`, a backend image in `backend/Dockerfile`, and a frontend/nginx image in `frontend/Dockerfile`. The reference deployment keeps PostgreSQL on a private network, exposes only the frontend port, and runs the research worker separately from the API. The current repository still has deterministic fixture evidence/agent implementations; production mode deliberately blocks fixture research until approved live evidence and model adapters are implemented and verified.

## Configuration and secrets

Use `.env.example` for local development and `.env.production.example` as a variable checklist only. Copy the production example to `.env.production` outside source control and replace every placeholder through a secret manager or deployment platform secret store.

Never commit:

- `DATABASE_URL` containing a real password.
- `POSTGRES_PASSWORD`.
- `UPSTOX_ACCESS_TOKEN` or any provider token.
- `API_KEYS_JSON` containing real API keys.
- A frontend `VITE_*` variable containing a secret. Vite embeds `VITE_*` values into browser JavaScript; only public configuration belongs there.

The backend reads environment variables using `pydantic-settings`. The following production guardrails fail startup before serving traffic when `ENVIRONMENT=production`:

- `AUTH_ENABLED=true`.
- `FIXTURE_MODE=false`.
- `AUTO_CREATE_SCHEMA=false`.
- `DATABASE_URL` is not the local default.
- `API_CORS_ORIGINS` contains explicit HTTPS origins and never `*`.
- `API_KEYS_JSON` contains at least one key.

API keys are a transitional authentication mechanism. For a public production service, put the API behind an OIDC/API gateway or replace the static-key boundary with a managed identity provider. Rotate keys through the secret manager, never through source control.

## Local development

PowerShell, from the repository root:

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk"
Copy-Item .env.example .env -Force
Copy-Item .env.example backend\.env -Force
docker compose up -d postgres

cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
alembic upgrade head
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

In a second PowerShell window:

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk\frontend"
Copy-Item .env.example .env -Force
npm ci
npm run dev -- --host 127.0.0.1
```

Open `http://127.0.0.1:5173`. The local API is `http://127.0.0.1:8000/api/v1/health`.

If Docker is unavailable, use the existing Windows PostgreSQL scripts instead of changing application code:

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk"
.\scripts\start-local-postgres.ps1
```

## Build and test before release

Run the complete repository verification:

```powershell
cd "C:\Users\yashwanth\OneDrive\Desktop\AI Research desk"
powershell -ExecutionPolicy Bypass -File .\scripts\verify.ps1
```

The release gate must include backend tests, offline Alembic validation, frontend tests, the frontend production build, and dependency audits in GitHub Actions. Do not release if any check fails.

Build the production images locally:

```powershell
docker build -t ai-research-desk/backend:local .\backend
docker build --build-arg VITE_API_BASE_URL=/api/v1 -t ai-research-desk/frontend:local .\frontend
docker compose -f docker-compose.production.yml --env-file .env.production config
```

The last command validates Compose interpolation. It does not deploy anything.

## Production deployment

Recommended production prerequisites:

1. A managed PostgreSQL 16-compatible service with automated backups, TLS, restricted network access, and a restore process; or a separately operated PostgreSQL service with the same controls. The bundled Compose PostgreSQL service is a reference/self-hosted option, not a substitute for managed backups.
2. A container registry for immutable backend/frontend image tags or digests.
3. A secret manager for database credentials, provider tokens, and API keys.
4. A TLS-terminating reverse proxy or load balancer in front of the frontend container.
5. Monitoring for HTTP 5xx responses, database connections, worker queue age, provider errors, and disk/backup status.

Prepare the environment on the deployment host:

```bash
cp .env.production.example .env.production
# Edit/inject every placeholder. Keep this file out of git and out of image layers.
chmod 600 .env.production
```

Build and publish immutable images from a trusted CI runner. Example registry flow:

```bash
export RELEASE_TAG="2026.12.10-<git-sha>"
docker build -t "$BACKEND_IMAGE:$RELEASE_TAG" ./backend
docker build --build-arg VITE_API_BASE_URL=/api/v1 -t "$FRONTEND_IMAGE:$RELEASE_TAG" ./frontend
docker push "$BACKEND_IMAGE:$RELEASE_TAG"
docker push "$FRONTEND_IMAGE:$RELEASE_TAG"
```

Set `BACKEND_IMAGE`, `FRONTEND_IMAGE`, and the immutable `IMAGE_TAG` in `.env.production`. Then run migrations as a one-off release step before changing application traffic:

```bash
docker compose --env-file .env.production -f docker-compose.production.yml pull
docker compose --env-file .env.production -f docker-compose.production.yml run --rm backend alembic upgrade head
docker compose --env-file .env.production -f docker-compose.production.yml up -d backend worker frontend
docker compose --env-file .env.production -f docker-compose.production.yml ps
```

The production Compose file does not publish PostgreSQL or FastAPI directly. Publish the frontend through the TLS reverse proxy. If the proxy is on the same host, proxy `https://research.example.com` to `http://127.0.0.1:8080`; otherwise place the frontend service behind the platform load balancer. Set `API_CORS_ORIGINS=https://research.example.com` to the exact browser origin. For a managed database, change the `DATABASE_URL` host and remove the bundled `postgres` service/dependency according to the platform's Compose deployment method.

Do not use `--reload` in production. The backend image uses Uvicorn workers, and the worker runs as a separate process. Scale the API and worker independently only after observing database connection usage and job throughput.

## Database migrations and PostgreSQL

Schema ownership belongs to Alembic. Keep `AUTO_CREATE_SCHEMA=false` in staging and production. Apply migrations once per release, using a controlled migration job:

```bash
docker compose --env-file .env.production -f docker-compose.production.yml run --rm backend alembic upgrade head
```

For a managed PostgreSQL connection, use the provider's TLS connection string where required, for example by adding its documented `sslmode`/certificate parameters to `DATABASE_URL`. URL-encode reserved characters in the database password before placing it in the connection URI. Restrict the database role to the application database and do not use a superuser for the application.

The application uses foreign keys, owner-scoped queries, immutable forecast fields, and durable research jobs. In `FIXTURE_MODE=false`, startup does not seed the synthetic company/market catalog; provision approved company/instrument reference data through a separate controlled import before enabling search. Risk rules are still initialized when absent. Verify migrations in staging with a copy of production-like data before applying them to production. Treat migrations as forward-only unless a tested downgrade is explicitly approved.

## Worker deployment

Set `RESEARCH_EXECUTION_MODE=queue` in staging/production. Run at least one worker using the same backend image and database configuration:

```bash
docker compose --env-file .env.production -f docker-compose.production.yml up -d worker
```

The worker claims durable jobs and retries according to `RESEARCH_JOB_MAX_ATTEMPTS`. Monitor the age and count of queued jobs. Do not run multiple workers with the same `RESEARCH_WORKER_ID`; use a unique ID per worker instance if horizontal scaling is enabled.

## Logging and error reporting

The backend writes structured request events to stdout/stderr, including request ID, method, path, status, and duration. Unhandled errors are logged with stack traces while the client receives a safe `INTERNAL_SERVER_ERROR` envelope. Preserve `X-Request-ID` from the edge, or let the backend generate one.

Production operators should:

- Ship container stdout/stderr to a centralized log system.
- Redact `DATABASE_URL`, API keys, provider tokens, authorization headers, and document contents from logs.
- Alert on 5xx rate, repeated `readiness_check_failed`, provider rate limits, failed jobs, and worker queue age.
- Add an approved error service such as Sentry/OpenTelemetry at the platform level only after a data-retention and PII review. No Sentry credentials are stored in this repository.

## Health checks

Use `/api/v1/health/live` for liveness and `/api/v1/health/ready` for readiness. The existing `/api/v1/health` remains compatible and performs a database check.

```bash
curl -fsS https://research.example.com/api/v1/health/live
curl -fsS https://research.example.com/api/v1/health/ready
```

Expected readiness is HTTP 200 with `{"status":"ok","database":"ready"}`. A database outage returns HTTP 503 and must remove the instance from traffic without restarting the whole database. See `docs/HEALTH_CHECKS.md` for probe semantics and incident actions.

## Backups and restore

Use managed PostgreSQL automated backups and point-in-time recovery for production. At minimum:

- Daily encrypted logical backup retained according to the approved retention policy.
- Provider-native continuous WAL/PITR enabled.
- Backup success alert and storage alert.
- Quarterly restore drill into an isolated database.
- A documented RPO/RTO approved by the owner.

Manual logical backup example; supply the connection through a secret manager or a protected `PGPASSFILE`, not a command-line password:

```bash
mkdir -p backups
pg_dump --format=custom --no-owner --file="backups/researchdesk-$(date -u +%Y%m%dT%H%M%SZ).dump" "$DATABASE_URL"
```

Restore into a new empty database during a drill:

```bash
createdb --maintenance-db=postgres "$RESTORE_DATABASE_NAME"
pg_restore --clean --if-exists --no-owner --dbname="$RESTORE_DATABASE_URL" backups/<backup-file>.dump
```

Never test restore by overwriting the live database. Verify migration version, row counts, health checks, owner isolation, and a representative research/report read after restore.

## Rate limiting, API security, CORS, and HTTPS

The production frontend nginx applies a baseline per-client API limit of 10 requests/second with a burst of 20, limits request bodies to 1 MiB, and adds common browser security headers. This is a first line of defense, not a substitute for gateway/WAF limits. Configure stricter authenticated and unauthenticated quotas at the managed edge, especially for provider-backed market-data and research endpoints.

The backend requires `X-API-Key` when `AUTH_ENABLED=true`; all owner-scoped records are resolved against the authenticated user. Use a gateway/OIDC identity layer for a public service, rotate keys, and disable unused keys. Do not expose API keys in browser JavaScript or `VITE_*` variables.

Terminate TLS at the reverse proxy/load balancer, redirect HTTP to HTTPS, enable HSTS only after HTTPS is confirmed on every required subdomain, and forward `X-Forwarded-Proto`/`X-Forwarded-For`. Keep the backend and database on private networks. CORS must list exact HTTPS frontend origins; do not use wildcard CORS with credentials or authentication.

## Provider usage and cost controls

The repository defaults to deterministic fixture providers. Live provider use is not claimed as verified. Before enabling a provider:

- Record the provider's terms, exchange entitlements, data-retention rules, and allowed use.
- Contract-test symbol mapping, timestamps, freshness, errors, and rate-limit responses.
- Set provider timeouts and edge quotas; never retry indefinitely.
- Keep `RESEARCH_JOB_MAX_ATTEMPTS` bounded and monitor duplicate provider calls.
- Cache normalized market snapshots where the provider terms permit it.
- Set a monthly budget alert and a circuit-breaker at the gateway/provider account.
- Keep live LLM/model calls behind an explicit adapter and budget; this repository currently uses deterministic agents.

## Rollback

Application rollback is image-based and should not require a database rollback:

```bash
export IMAGE_TAG=<previous-verified-release-tag>
docker compose --env-file .env.production -f docker-compose.production.yml pull
docker compose --env-file .env.production -f docker-compose.production.yml up -d backend worker frontend
docker compose --env-file .env.production -f docker-compose.production.yml ps
```

If a migration is implicated, stop new traffic, preserve logs and the database backup, and use the approved migration rollback plan. Do not run `alembic downgrade` against production by guesswork. Prefer a forward corrective migration after restore testing. Roll back the frontend and API together when their contracts changed.

## Release checklist

- [ ] CI tests, dependency audits, and production image builds pass.
- [ ] Image tags are immutable and recorded with the commit SHA.
- [ ] Staging migration and smoke tests pass.
- [ ] Production secrets are injected by a secret manager.
- [ ] `ENVIRONMENT=production` guardrails pass at startup.
- [ ] TLS, exact CORS, gateway rate limits, and API authentication are active.
- [ ] Database backup and restore drill status is known.
- [ ] Liveness/readiness, logs, worker queue, provider health, and 5xx alerts are active.
- [ ] Rollback image and migration plan are identified before release.
