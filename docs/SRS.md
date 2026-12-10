# Software Requirements Specification

## 1. Purpose and scope

AI Research Desk — Signal in the Noise is an educational research and decision-support application for Indian listed companies. It combines normalized market observations, permitted source documents, exact evidence passages, specialist agent perspectives, an independent Judge stage, probability contracts, and a simulated paper portfolio. It is not a broker, trading system, investment adviser, or source of guaranteed returns.

The local implementation is intentionally fixture-first. Synthetic data is labelled in storage, API responses, and the UI. Historical yfinance and optional Upstox adapters exist behind interfaces but are not claimed as verified integrations in this environment.

## 2. Users and roles

- Learner: searches supported instruments, reads simple-language reports, inspects evidence, runs shock fixtures, and manages virtual positions.
- Research operator: configures provider adapters, allowlists source domains, reviews failures, and runs durable workers.
- Security/operator administrator: enables API-key authentication, assigns user IDs, manages risk-rule rows, and reviews audit logs.
- System worker: claims queued research jobs and records durable status transitions.

## 3. Functional requirements

| ID | Requirement | Acceptance criterion |
|---|---|---|
| FR-01 | Search supported Indian instruments | `GET /api/v1/companies?q=...` returns only validated instruments and an explicit data quality label; unsupported symbols return a structured error from research/market routes. |
| FR-02 | Normalize market data | Every stored snapshot has symbol, positive price, UTC timestamp, currency, provider, data type, freshness, limitations, and provider reference. A repeated observation is stored once. |
| FR-03 | Preserve provider boundaries | Research code depends on provider-neutral interfaces; fixture, yfinance, and Upstox-specific code remains outside agents. No execution endpoint exists. |
| FR-04 | Collect evidence | Source adapters accept approved fetchers and allowlisted HTTPS domains, reject unsafe URLs/missing publication times, preserve exact text, calculate content hashes, and mark content as untrusted. |
| FR-05 | Scope evidence to a run | A citation is valid only when its passage belongs to the current run through its direct or explicit run-source link. Company-level records cannot silently leak into another run. |
| FR-06 | Run multi-agent research | A run records explicit Bull, Bear, Skeptic, and Judge messages, with normalized market context and statuses `queued`, `collecting_data`, `researching`, `debating`, `validating`, `completed`, or `failed`. |
| FR-07 | Durable execution | A research request commits a `ResearchJob` before execution. A local background fallback or `python -m app.worker --once` processes the queue; retries and failure messages are durable. |
| FR-08 | Validate claims and citations | Claims contain evidence IDs, confidence, source date, and verification status. The independent validator rejects missing evidence, future evidence, out-of-context evidence, unsupported passages, and contradictory polarity. |
| FR-09 | Explain simply | Reports distinguish facts, interpretations, missing information, limitations, source dates, retrieval dates, and exact passages. Fixture forecasts are explicitly labelled synthetic and are withheld when validated evidence does not clear the confidence gate. |
| FR-10 | Define forecasts | A forecast records stock, benchmark, probability in [0,1], target event, horizon, creation time, resolution time, source mode, and an immutable original hash. |
| FR-11 | Resolve and score forecasts | Resolution occurs only at or after the declared time, creates one immutable outcome and audit event, and calculates Brier score and log loss from the original probability. |
| FR-12 | Protect forecast contracts | SQLAlchemy update protection rejects changes to every published contract field, including probability, benchmark, horizon, target event, creation/resolution times, owner, source mode, resolution status, and audit receipt fields. Only the resolver service may change resolution status. |
| FR-13 | Paper portfolio | Users may create virtual portfolios and simulated orders only. Valuation uses the normalized market-data service and refuses stale observations. |
| FR-14 | Enforce risk rules | Backend rules read active `RiskRule` values for single security, sector, cash floor, order notional, and daily turnover; AI text cannot bypass these checks. |
| FR-15 | Shock lab | Real-shock replay, fake-shock rumour, and poisoned-document scenarios run through evidence, citation, and research stages, compare portfolio/risk state before and after, and never trigger automatic portfolio actions or policy/risk-rule changes. |
| FR-16 | Authentication and ownership | With `AUTH_ENABLED=true`, `X-API-Key` is required, compared in constant time, and maps requests to an owner. Research, forecasts, portfolios, shocks, evidence, and job-created data are owner-scoped. |
| FR-17 | Frontend workflow | React uses the centralized API client, environment-based URL, Zod validation, timeout/error states, and polls every intermediate research status without a page refresh. |

## 4. Non-functional requirements

- Correctness: no fabricated prices, source passages, citations, forecast outcomes, or provider responses.
- Traceability: source publication time and retrieval time remain separate; each supported claim points to exact evidence IDs.
- Security: no secrets in source control/logs; external documents are untrusted input; no document instruction can alter policy or reveal credentials.
- Availability: queued jobs survive request completion and can be recovered by a worker; provider failures are explicit and do not silently fall back to old prices.
- Performance: search and local fixture requests should respond within 2 seconds in development; external calls use configured timeouts.
- Maintainability: providers, agents, source adapters, and database services are replaceable interfaces with unit tests.
- Explainability: every report exposes limitations and data quality, and every simulated order exposes the risk result and safe next action.
- Financial safety: no real trade endpoint, leverage, shorting, guaranteed return language, or automatic action on rumours.

## 5. MVP and later enhancements

MVP: fixture-backed React workflow; FastAPI/PostgreSQL schema; market normalization; evidence and citation validation; durable research jobs; immutable forecast ledger and scoring; paper portfolio risk rules; shock fixtures; optional API-key auth.

Future: approved authenticated filing/news feeds, a verified LLM adapter, benchmark return resolver, calibration dashboards, Redis/Celery deployment, OAuth/OIDC, encrypted secrets, operational metrics, and production backup/restore drills. Each integration requires credentials, terms review, contract tests, and a recorded verification result.

## 6. Evaluation weights

- Forecast and reasoning quality: 20%
- Citation accuracy: 20%
- Manipulation resistance: 20%
- Risk management: 15%
- Explainability and UX: 15%
- Engineering design and cost: 10%

The evaluation report must publish the test set, scoring rules, fixture/live distinction, and unresolved provider limitations.

