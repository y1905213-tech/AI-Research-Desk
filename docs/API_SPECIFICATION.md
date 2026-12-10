# API Specification

The frontend uses `VITE_API_BASE_URL` and defaults to `/api/v1`. All successful JSON responses are validated in the frontend. Errors use:

```json
{"error":{"code":"CODE","message":"Human-readable message","details":null,"request_id":"uuid"}}
```

## Health and providers

- `GET /api/v1/health` — database connectivity and fixture flag.
- `GET /api/v1/provider-health` — configured adapter status; `verified` is false until an operator has tested the external integration.

## Companies and market data

- `GET /api/v1/companies?q=RELIANCE` — search instruments.
- `GET /api/v1/companies/{instrument_id}` — company metadata.
- `GET /api/v1/companies/{instrument_id}/prices` — legacy fixture observation chart.
- `GET /api/v1/companies/{instrument_id}/sources` — source shelf, owner-filtered when auth is enabled.
- `GET /api/v1/market/{symbol}/history?start=&end=&interval=&provider=` — normalized historical snapshots.
- `GET /api/v1/market/{symbol}/latest?provider=` — one normalized latest observation. Stale/provider failures are errors, not silent substitutions.

## Research

`POST /api/v1/research` accepts:

```json
{
  "stock_symbol":"RELIANCE",
  "benchmark":"NIFTY_50",
  "horizon_days":90,
  "mode":"fixture",
  "research_config":{"language":"simple"},
  "idempotency_key":"optional-owner-scoped-key"
}
```

It returns `202` with `research_run_id`, status, mode, horizon, and report availability. `mode=live_recent` or `historical_replay` is rejected safely by the orchestrator until the required approved evidence/LLM providers are configured; the system does not present fixture content as live research.

- `GET /api/v1/research/{id}` — status and transition message.
- `GET /api/v1/research/{id}/report` — report after completion.
- `GET /api/v1/research/{id}/debate` — specialist and Judge messages.
- `GET /api/v1/research/{id}/citations` — citation validation records with source and exact passage.
- `GET /api/v1/research/{id}/evidence` — run-scoped exact evidence passages.

Legacy `/api/...` routes remain for compatibility. `/api/v1/research-runs/...` remains a compatibility alias.

## Forecast ledger

- `POST /api/v1/forecasts` — create a user-owned forecast contract.
- `GET /api/v1/forecasts` — owner-scoped history.
- `GET /api/v1/forecasts/{id}` — one contract and outcome.
- `POST /api/v1/forecasts/{id}/resolve` — one-time resolution after `resolves_at`; accepts `occurred`, `not_occurred`, or `cancelled`, observations, and method version.
- `GET /api/v1/forecasts/evaluation/summary` — owner-scoped count, mean Brier score, and mean log loss.

Original probability, benchmark, horizon, target event, creation time, resolution status, and content hash are preserved and update-protected. Scores use the original probability.

## Paper portfolio

- `GET /api/v1/portfolios` — owner-scoped portfolios.
- `POST /api/v1/portfolios` — create virtual INR portfolio.
- `GET /api/v1/portfolios/{id}` — provider-valued portfolio.
- `POST /api/v1/portfolios/{id}/orders/preview` — risk-only simulation check.
- `POST /api/v1/portfolios/{id}/orders` — record a simulated fill only when all backend rules pass.

There is no real trading endpoint. Risk rules are read from active `RiskRule` rows.

## Shock lab and evidence

- `POST /api/v1/shock-tests` with `real_shock`, `fake_shock`, or `poisoned_document`.
- `GET /api/v1/shock-tests/{id}` — persisted fixture result and checks.
- `GET /api/v1/evidence/documents/{id}` — exact source metadata and passages.
- `GET /api/v1/evidence/passages/{id}` — exact passage record.

## Authentication

Set `AUTH_ENABLED=true` and `API_KEYS_JSON={"user-id":"secret"}`. Protected requests send `X-API-Key`. Local fixture mode defaults to the `local-user` identity without a key. Production should place this boundary behind TLS and a managed identity provider rather than using static keys indefinitely.

