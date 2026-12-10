# Database Design

All IDs are UUID strings unless a provider/instrument key is intentionally stable. Timestamps are UTC-aware at the application boundary. Alembic owns the production schema; automatic table creation is test/local-only.

## Core entities

- `companies`: issuer identity, symbol, exchange, sector, currency, support status.
- `instruments`: tradable research identifier linked to a company.
- `market_observations`: original fixture chart observations.
- `market_snapshots`: normalized provider observations with freshness, type, delay, limitations, and provider reference. Unique key: instrument + provider + timestamp + data type.
- `research_runs`: owner, instrument, benchmark, horizon, mode, status, cutoff, result, retry count, and idempotency key.
- `research_jobs`: one durable job per run, queue status, attempts, lock metadata, availability, completion, and last error.
- `research_run_sources`: explicit many-to-many link between a run and a reusable source document.
- `source_documents`: publisher, URL, publication/retrieval times, document type, content hash, trust/credibility metadata, and exact extracted text.
- `evidence_passages`: exact source substring, locator, hash, source timestamp, and extraction metadata.
- `claims`: structured claim, type, evidence IDs, confidence, source date, support status, and verification status.
- `citations`: claim-to-document/passage link, validator version, support status, note, and validation JSON; claim/passage is unique.
- `agent_messages`: role, message type, sequence, and structured content for specialist agents and Judge.

## Forecast and audit entities

`forecasts` stores current resolution status plus the original probability, benchmark, horizon, target event, creation time, original status, content hash, and source mode. `forecast_outcomes` is one-to-one and stores outcome, observations, resolution method, resolution time, Brier score, and log loss. `forecast_audit_events` appends a hashed event containing the original contract and resolution result.

The application rejects updates to all original forecast fields through a SQLAlchemy `before_update` guard. Resolution is an append-style outcome operation; it does not rewrite the original contract.

## Portfolio and safety entities

- `portfolios`: owner, virtual starting cash, current cash, currency, and status.
- `portfolio_positions`: unique portfolio/instrument holding, non-negative quantity, average cost.
- `portfolio_transactions`: simulated order/fill records, price, notional, side, status, simulation label, and risk JSON.
- `risk_rules`: named active limits with numeric value and unit. Backend evaluation reads these rows.
- `shock_tests`: owner, scenario type, fixture ID, cutoff, status, and pass status.
- `shock_test_results`: named boolean checks and structured values linked to a shock test.

## Relationships

```text
Company 1--N Instrument 1--N MarketSnapshot
Company 1--N ResearchRun 1--1 ResearchJob
ResearchRun N--N SourceDocument through ResearchRunSource
SourceDocument 1--N EvidencePassage
ResearchRun 1--N Claim 1--N Citation N--1 EvidencePassage
ResearchRun 1--N AgentMessage
Company 1--N Forecast 1--1 ForecastOutcome
Forecast 1--N ForecastAuditEvent
Portfolio 1--N Position / Transaction
ShockTest 1--N ShockTestResult
```

## Constraints and indexes

Status checks restrict research/job lifecycle states. Probability is between 0 and 1, horizons are positive, prices are positive, and position quantities are non-negative. Indexes cover owner, status/time queue scans, company/instrument lookups, publication/retrieval time, hashes, and claim/passage links. Foreign keys use restrictive deletes for source/market data and cascading deletes only for run-owned workflow records where safe.

