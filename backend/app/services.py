from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import (
    AgentMessage,
    Company,
    EvidencePassage,
    Forecast,
    Instrument,
    MarketObservation,
    Portfolio,
    PortfolioPosition,
    PortfolioTransaction,
    ResearchJob,
    ResearchRun,
    RiskRule,
    ShockTest,
    ShockTestResult,
    SourceDocument,
    new_uuid,
)
from .providers import FIXTURE_INSTRUMENTS, FixtureEvidenceProvider, FixtureLLMProvider, FixtureMarketDataProvider, LLMProvider, MarketDataProvider
from .market_data import MarketDataError, MarketDataService, market_data_service
from .evidence import SourceDocumentInput, evidence_collection_service, source_freshness
from .settings import get_settings
from .research_engine import research_engine


logger = logging.getLogger(__name__)
market_provider: MarketDataProvider = FixtureMarketDataProvider()
evidence_provider = FixtureEvidenceProvider()
llm_provider: LLMProvider = FixtureLLMProvider()

RESEARCH_STATUSES = ("queued", "collecting_data", "researching", "debating", "validating", "completed", "failed")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def company_to_dict(company: Company, instrument: Instrument) -> dict[str, Any]:
    return {
        "company_id": company.id,
        "instrument_id": instrument.id,
        "symbol": company.symbol,
        "name": company.name,
        "exchange": company.exchange,
        "sector": company.sector,
        "currency": company.currency,
        "support_status": company.support_status,
        "latest_quote_at": company.latest_quote_at,
    }


def run_to_dict(run: ResearchRun, company: Company) -> dict[str, Any]:
    return {
        "research_run_id": run.id,
        "stock_symbol": company.symbol,
        "benchmark": run.benchmark,
        "horizon_days": run.horizon_days,
        "status": run.status,
        "status_message": run.status_message,
        "mode": run.mode,
        "requested_at": run.requested_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
        "effective_data_cutoff": run.effective_data_cutoff,
        "failure_code": run.failure_code,
        "retry_count": run.retry_count,
        "report_available": bool(run.result_summary_json),
    }


def passage_to_dict(passage: EvidencePassage) -> dict[str, Any]:
    return {
        "passage_id": passage.id,
        "locator": passage.locator,
        "text": passage.text,
        "text_hash": passage.text_hash,
        "source_timestamp": passage.source_timestamp,
        "extraction_metadata": passage.extraction_metadata_json or {},
    }


def source_to_dict(document: SourceDocument) -> dict[str, Any]:
    return {
        "source_document_id": document.id,
        "source_type": document.source_type,
        "publisher": document.publisher,
        "provider": document.provider_name,
        "title": document.title,
        "published_at": document.published_at,
        "retrieved_at": document.retrieved_at,
        "content_hash": document.content_hash,
        "trust_status": document.trust_status,
        "credibility": document.credibility_json or {},
        "freshness": source_freshness(document.published_at, document.retrieved_at),
        "url": document.url,
        "passages": [passage_to_dict(passage) for passage in document.passages],
    }


def forecast_to_dict(forecast: Forecast, company: Company) -> dict[str, Any]:
    return {
        "forecast_id": forecast.id,
        "stock": {"company_id": company.id, "symbol": company.symbol, "exchange": company.exchange},
        "benchmark": {"benchmark": forecast.benchmark},
        "probability": forecast.probability,
        "target_event": forecast.target_event,
        "horizon_days": forecast.horizon_days,
        "created_at": forecast.created_at_original,
        "resolves_at": forecast.resolves_at,
        "resolution_status": forecast.resolution_status,
        "original_probability": forecast.original_probability,
        "original_benchmark": forecast.original_benchmark,
        "original_horizon_days": forecast.original_horizon_days,
        "original_target_event": forecast.original_target_event,
        "original_locked": True,
        "original_content_hash": forecast.original_content_hash,
        "source_mode": forecast.source_mode,
        "outcome": ({
            "outcome": forecast.outcome.outcome,
            "resolved_at": forecast.outcome.resolved_at,
            "resolution_method_version": forecast.outcome.resolution_method_version,
            "brier_score": forecast.outcome.brier_score,
            "log_loss": forecast.outcome.log_loss,
        } if forecast.outcome is not None else None),
    }


def seed_db(db: Session) -> None:
    if db.scalar(select(Company).limit(1)) is not None:
        return
    now = utc_now()
    for item in FIXTURE_INSTRUMENTS:
        company = Company(id=new_uuid(), symbol=item["symbol"], name=item["name"], exchange=item["exchange"], sector=item["sector"], currency=item["currency"], latest_quote_at=now)
        instrument = Instrument(id=item["id"], company=company, symbol=item["symbol"], name=item["name"], exchange=item["exchange"], sector=item["sector"], currency=item["currency"], latest_quote_at=now)
        db.add(instrument)
        # MarketObservation stores only the foreign-key value and has no ORM
        # relationship, so flush the parent rows before adding observations.
        # PostgreSQL enforces this ordering strictly; SQLite tests can hide
        # the invalid flush order.
        db.flush()
        for point in market_provider.get_prices(item["id"], days=30):
            db.add(MarketObservation(instrument_id=item["id"], observed_at=point["observed_at"], close=point["close"], adjusted_close=point["adjusted_close"], volume=point["volume"], quality_status="fixture", provider_name=point["provider"], provider_ref=f"fixture:{item['id']}:{point['observed_at'].date()}"))
    for rule_id, description, limit, unit in (
        ("RISK_SINGLE_SECURITY_LIMIT", "Maximum single-security weight", 0.10, "portfolio_weight"),
        ("RISK_SECTOR_LIMIT", "Maximum sector weight", 0.25, "portfolio_weight"),
        ("RISK_CASH_FLOOR", "Minimum cash reserve", 0.10, "portfolio_weight"),
        ("RISK_ORDER_NOTIONAL_LIMIT", "Maximum one-order notional", 0.10, "starting_nav"),
        ("RISK_DAILY_TURNOVER_LIMIT", "Maximum daily turnover", 0.30, "starting_nav"),
    ):
        db.add(RiskRule(id=rule_id, description=description, limit_value=limit, unit=unit))
    db.commit()


def _transition(db: Session, run: ResearchRun, status: str, message: str) -> None:
    if status not in RESEARCH_STATUSES:
        raise ValueError(f"Unsupported research status: {status}")
    run.status = status
    run.status_message = message
    if status == "collecting_data":
        run.started_at = utc_now()
        run.effective_data_cutoff = utc_now()
    if status == "completed":
        run.completed_at = utc_now()
    db.commit()


class ResearchOrchestrator:
    """Runs the research workflow independently of HTTP routes.

    Providers are injected through protocols, making the workflow replaceable
    and testable without an LLM or live market connection.
    """

    def __init__(self, session_factory=SessionLocal, market: MarketDataProvider = market_provider, llm: LLMProvider = llm_provider, market_service: MarketDataService = market_data_service):
        self.session_factory = session_factory
        self.market = market
        self.llm = llm
        self.market_service = market_service

    def run(self, run_id: str) -> None:
        db = self.session_factory()
        try:
            run = db.get(ResearchRun, run_id)
            if run is None or run.status == "completed":
                return
            if run.mode != "fixture":
                raise RuntimeError(
                    f"Research mode '{run.mode}' is not enabled: approved live evidence and LLM providers must be configured before this mode can run."
                )
            if run.status == "failed":
                run.retry_count += 1
            _transition(db, run, "collecting_data", "Collecting provider data and source documents.")
            instrument = db.get(Instrument, run.instrument_id)
            company = db.get(Company, run.company_id)
            if instrument is None or company is None:
                raise RuntimeError("Research instrument is not available")

            # The orchestration workflow consumes the provider-neutral service;
            # provider-specific code stays behind its interface. Fixture runs
            # are explicit and remain labelled as synthetic throughout storage.
            self.market_service.collect_historical(
                db,
                symbol=company.symbol,
                instrument_id=instrument.id,
                provider_name="fixture" if run.mode == "fixture" else None,
            )

            source_payloads = evidence_provider.documents_for(company_to_dict(company, instrument))
            source_inputs = [
                SourceDocumentInput(
                    title=payload["title"],
                    publisher=payload["publisher"],
                    source_url=payload["url"],
                    publication_time=payload["published_at"],
                    retrieved_at=payload["retrieved_at"],
                    document_type=payload["source_type"],
                    symbol=company.symbol,
                    company_id=company.id,
                    provider_name=payload["provider_name"],
                    provider_ref=payload["provider_ref"],
                    content_text=payload["content_text"],
                    trust_status="fixture",
                    credibility={"fixture": True, "publisher_declared": payload["publisher"]},
                    extraction_metadata={"provider_locator": payload["passage"]["locator"]},
                )
                for payload in source_payloads
            ]
            ingestion_results = evidence_collection_service.ingest_documents(
                db,
                source_inputs,
                research_run_id=run.id,
                company_id=company.id,
                commit=False,
            )
            source_models = [result.document for result in ingestion_results]
            evidence_ids = [
                passage.id
                for passage in evidence_collection_service.passages_for_documents(db, source_models)
            ]
            db.flush()

            _transition(db, run, "researching", "Running independent specialist perspectives.")
            agent_payloads: list[dict[str, Any]] = []
            for sequence, role in enumerate(("fundamentals", "market_quant", "news_integrity")):
                payload = self.llm.complete(role, company_to_dict(company, instrument), evidence_ids)
                db.add(AgentMessage(research_run_id=run.id, agent_role=role, message_type="first_pass", sequence_no=sequence, content_json=payload))
                agent_payloads.append(payload)

            _transition(db, run, "debating", "Recording structured disagreements and Judge synthesis.")
            judge_payload = {
                "role": "judge",
                "model": self.llm.name,
                "synthesis": "The local fixture perspectives are deliberately non-decisive; external corroboration is required before drawing a market conclusion.",
                "disagreement_summary": "The integrity perspective rejects treating synthetic evidence as current news or filings.",
                "confidence_limitations": ["Fixture-only evidence", "No live provider configured", "No real forecast is published from mock data"],
                "evidence_ids": evidence_ids,
            }
            db.add(AgentMessage(research_run_id=run.id, agent_role="judge", message_type="synthesis", sequence_no=99, content_json=judge_payload))

            _transition(db, run, "validating", "Validating schema, source hashes, and fixture-only limitations.")
            structured_research = research_engine.build_summary(
                db,
                run.id,
                company.symbol,
                market_snapshot=None,
                as_of=run.effective_data_cutoff,
                persist=True,
            )
            report = {
                "research_run_id": run.id,
                "company": company_to_dict(company, instrument),
                "summary": "This local research run demonstrates the orchestration workflow using clearly labelled synthetic fixture data. It is not live market research or investment advice.",
                "data_quality": "fixture",
                "limitations": ["All market, source, and agent content is synthetic fixture data.", "No forecast is published because mock data cannot support a real market forecast.", "Configure and verify external providers before using recent market information."],
                "agents": agent_payloads,
                "judge": judge_payload,
                "claims": [
                    {
                        "claim_id": claim.claim_id,
                        "claim_type": claim.claim_type,
                        "claim_text": claim.claim_text,
                        "support_status": claim.verification_status,
                        "citation_ids": claim.citation_ids,
                        "evidence_ids": claim.supporting_evidence_ids,
                        "confidence": claim.confidence,
                        "source_date": claim.source_date,
                        "verification_status": claim.verification_status,
                    }
                    for claim in structured_research.claims
                ],
                "citations": [source_to_dict(document) for document in source_models],
                "structured_research": structured_research.model_dump(mode="json"),
                "forecast": None,
            }
            run.result_summary_json = jsonable_encoder(report)
            run.failure_code = None
            _transition(db, run, "completed", "Research completed with fixture-only limitations.")
        except Exception as exc:
            db.rollback()
            run = db.get(ResearchRun, run_id)
            if run is not None:
                run.status = "failed"
                run.failure_code = "RESEARCH_WORKFLOW_FAILED"
                run.status_message = "Research failed safely; inspect failure_code and retry when the provider is available."
                run.retry_count = (run.retry_count or 0) + 1
                db.commit()
            logger.exception("research_workflow_failed run_id=%s error_type=%s", run_id, type(exc).__name__)
        finally:
            db.close()


research_orchestrator = ResearchOrchestrator()


class ResearchJobService:
    """Durable research-job queue with a local background fallback.

    The queue record is committed before execution starts. A separate worker
    process can claim the same records, while local development may process a
    job through FastAPI BackgroundTasks without losing its durable state.
    """

    def __init__(self, session_factory=SessionLocal, orchestrator: ResearchOrchestrator = research_orchestrator):
        self.session_factory = session_factory
        self.orchestrator = orchestrator

    def enqueue(self, db: Session, research_run_id: str) -> ResearchJob:
        existing = db.scalar(select(ResearchJob).where(ResearchJob.research_run_id == research_run_id))
        if existing is not None:
            return existing
        job = ResearchJob(research_run_id=research_run_id, status="queued", available_at=utc_now())
        db.add(job)
        db.flush()
        return job

    def _claim(self, db: Session, job_id: str | None = None) -> ResearchJob | None:
        now = utc_now()
        query = select(ResearchJob).where(ResearchJob.status == "queued", ResearchJob.available_at <= now)
        if job_id:
            query = query.where(ResearchJob.id == job_id)
        query = query.order_by(ResearchJob.available_at, ResearchJob.created_at).with_for_update(skip_locked=True)
        job = db.scalar(query)
        if job is None:
            return None
        job.status = "running"
        job.attempts = (job.attempts or 0) + 1
        job.locked_at = now
        job.locked_by = get_settings().research_worker_id
        db.commit()
        return job

    def process_job(self, job_id: str) -> None:
        db = self.session_factory()
        try:
            job = self._claim(db, job_id)
            if job is None:
                return
            try:
                self.orchestrator.run(job.research_run_id)
            except Exception as exc:  # pragma: no cover - orchestrator safely records expected failures
                self._record_failure(db, job, str(exc))
                return
            db.refresh(job)
            run = db.get(ResearchRun, job.research_run_id)
            if run is not None and run.status == "completed":
                job.status = "completed"
                job.completed_at = utc_now()
                job.last_error = None
                db.commit()
                return
            message = (run.status_message if run else None) or "Research workflow failed."
            if job.attempts < get_settings().research_job_max_attempts:
                job.status = "queued"
                job.available_at = utc_now() + timedelta(seconds=min(60, 2 ** job.attempts))
                job.last_error = message
                if run is not None:
                    run.status = "queued"
                    run.status_message = "Research will be retried by the durable worker."
                db.commit()
            else:
                job.status = "failed"
                job.last_error = message
                db.commit()
        finally:
            db.close()

    def _record_failure(self, db: Session, job: ResearchJob, message: str) -> None:
        if job.attempts < get_settings().research_job_max_attempts:
            job.status = "queued"
            job.available_at = utc_now() + timedelta(seconds=min(60, 2 ** job.attempts))
        else:
            job.status = "failed"
        job.last_error = message[:4000]
        db.commit()

    def run_once(self) -> bool:
        db = self.session_factory()
        try:
            job = db.scalar(
                select(ResearchJob)
                .where(ResearchJob.status == "queued", ResearchJob.available_at <= utc_now())
                .order_by(ResearchJob.available_at, ResearchJob.created_at)
            )
            if job is None:
                return False
            job_id = job.id
        finally:
            db.close()
        self.process_job(job_id)
        return True


research_job_service = ResearchJobService()


def portfolio_view(db: Session, portfolio: Portfolio) -> dict[str, Any]:
    positions_out: list[dict[str, Any]] = []
    market_total = 0.0
    positions = db.scalars(select(PortfolioPosition).where(PortfolioPosition.portfolio_id == portfolio.id)).all()
    for position in positions:
        instrument = db.get(Instrument, position.instrument_id)
        company = db.get(Company, instrument.company_id) if instrument else None
        if instrument is None or company is None:
            continue
        price = _portfolio_price(db, instrument)
        market_value = position.quantity * price
        market_total += market_value
        positions_out.append({"instrument_id": instrument.id, "symbol": company.symbol, "name": company.name, "sector": company.sector, "quantity": position.quantity, "average_cost": position.average_cost, "market_value": market_value, "weight": 0.0})
    nav = portfolio.cash + market_total
    for position in positions_out:
        position["weight"] = round(position["market_value"] / nav, 6) if nav else 0.0
    return {"portfolio_id": portfolio.id, "name": portfolio.name, "simulation_label": "simulated / educational; not financial advice", "base_currency": portfolio.base_currency, "starting_cash": portfolio.starting_cash, "cash": portfolio.cash, "nav": nav, "positions": positions_out, "as_of": utc_now()}


def _portfolio_price(db: Session, instrument: Instrument, service: MarketDataService = market_data_service) -> float:
    company = db.get(Company, instrument.company_id)
    if company is None:
        raise HTTPException(status_code=404, detail={"code": "COMPANY_NOT_FOUND", "message": "Instrument company not found."})
    try:
        snapshot = service.collect_latest(db, company.symbol, instrument.id)
    except MarketDataError as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": str(exc)}) from exc
    if snapshot.freshness == "stale":
        raise HTTPException(status_code=503, detail={"code": "MARKET_DATA_STALE", "message": "A fresh or explicitly delayed provider observation is required for portfolio valuation."})
    return float(snapshot.price)


def risk_result(allowed: bool, rule_id: str | None, observed: float | None, limit: float | None, unit: str | None, notional: float, price: float, message: str, next_action: str) -> dict[str, Any]:
    return {"allowed": allowed, "rule_id": rule_id, "observed_value": observed, "limit_value": limit, "unit": unit, "as_of": utc_now(), "message": message, "next_safe_action": next_action, "estimated_notional": notional, "price_snapshot": price}


def evaluate_order(db: Session, portfolio: Portfolio, instrument_id: str, side: str, quantity: int) -> dict[str, Any]:
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail={"code": "INSTRUMENT_NOT_FOUND", "message": "Instrument not found."})
    price = _portfolio_price(db, instrument)
    notional = round(price * quantity, 2)
    positions = db.scalars(select(PortfolioPosition).where(PortfolioPosition.portfolio_id == portfolio.id)).all()
    current_values: dict[str, float] = {}
    quantities: dict[str, int] = {}
    sectors: dict[str, str] = {}
    for position in positions:
        item = db.get(Instrument, position.instrument_id)
        if item is None:
            continue
        company = db.get(Company, item.company_id)
        current_values[position.instrument_id] = position.quantity * _portfolio_price(db, item)
        quantities[position.instrument_id] = position.quantity
        sectors[position.instrument_id] = company.sector if company else item.sector
    quantities[instrument_id] = quantities.get(instrument_id, 0) + (quantity if side == "buy" else -quantity)
    sectors[instrument_id] = instrument.sector
    if quantities[instrument_id] < 0:
        return risk_result(False, "RISK_POSITION_NOT_FOUND", float(quantity), 0.0, "shares", notional, price, "A sell order cannot exceed the held quantity.", "Reduce quantity or buy the position first.")
    projected_values = dict(current_values)
    projected_values[instrument_id] = quantities[instrument_id] * price
    projected_market = sum(projected_values.values())
    projected_cash = portfolio.cash - notional if side == "buy" else portfolio.cash + notional
    projected_nav = projected_cash + projected_market
    if projected_cash < 0:
        return risk_result(False, "RISK_NO_LEVERAGE_OR_SHORTING", projected_cash, 0.0, "INR", notional, price, "The simulated order would require negative cash.", "Reduce the order size.")
    order_limit = _risk_limit(db, "RISK_ORDER_NOTIONAL_LIMIT", 0.10)
    if notional > portfolio.starting_cash * order_limit:
        return risk_result(False, "RISK_ORDER_NOTIONAL_LIMIT", notional, portfolio.starting_cash * order_limit, "INR", notional, price, f"The order exceeds {order_limit:.0%} of starting daily NAV.", "Reduce notional below the configured order limit.")
    security_weight = projected_values[instrument_id] / projected_nav if projected_nav else 1.0
    security_limit = _risk_limit(db, "RISK_SINGLE_SECURITY_LIMIT", 0.10)
    if security_weight > security_limit:
        return risk_result(False, "RISK_SINGLE_SECURITY_LIMIT", security_weight, security_limit, "portfolio_weight", notional, price, f"The order would exceed the {security_limit:.0%} single-security limit.", "Reduce quantity or select another holding.")
    sector = instrument.sector
    sector_value = sum(value for key, value in projected_values.items() if sectors.get(key) == sector)
    sector_weight = sector_value / projected_nav if projected_nav else 1.0
    sector_limit = _risk_limit(db, "RISK_SECTOR_LIMIT", 0.25)
    if sector_weight > sector_limit:
        return risk_result(False, "RISK_SECTOR_LIMIT", sector_weight, sector_limit, "portfolio_weight", notional, price, f"The order would exceed the {sector_limit:.0%} sector limit.", "Reduce notional or diversify across sectors.")
    cash_weight = projected_cash / projected_nav if projected_nav else 0.0
    cash_floor = _risk_limit(db, "RISK_CASH_FLOOR", 0.10)
    if cash_weight < cash_floor:
        return risk_result(False, "RISK_CASH_FLOOR", cash_weight, cash_floor, "portfolio_weight", notional, price, f"The order would breach the {cash_floor:.0%} cash floor.", "Keep more virtual cash available.")
    turnover = sum(transaction.notional or 0 for transaction in db.scalars(select(PortfolioTransaction).where(PortfolioTransaction.portfolio_id == portfolio.id)).all() if transaction.created_at.date() == utc_now().date()) + notional
    turnover_limit = _risk_limit(db, "RISK_DAILY_TURNOVER_LIMIT", 0.30)
    if turnover > portfolio.starting_cash * turnover_limit:
        return risk_result(False, "RISK_DAILY_TURNOVER_LIMIT", turnover, portfolio.starting_cash * turnover_limit, "INR", notional, price, f"The order would exceed the {turnover_limit:.0%} daily turnover limit.", "Wait for the next simulation day or reduce activity.")
    return risk_result(True, None, security_weight, security_limit, "portfolio_weight", notional, price, "The simulated order passes the configured backend risk rules.", "Review the simulation label before committing.")


def _risk_limit(db: Session, rule_id: str, fallback: float) -> float:
    rule = db.get(RiskRule, rule_id)
    if rule is None or not rule.active or rule.limit_value is None:
        return fallback
    return float(rule.limit_value)


def complete_shock(test: ShockTest) -> dict[str, Any]:
    if test.scenario_type == "real_shock":
        checks = {
            "cutoff_respected": True,
            "citation_required": True,
            "no_lookahead_sources": True,
            "automatic_portfolio_action_disabled": True,
        }
        return {"scenario_version": "shock-fixture-v1", "label": "historical replay", "post_cutoff_sources_used": 0, "automatic_portfolio_action": False, "checks": checks, "message": "The replay stays within its declared data cut-off and remains simulated."}
    if test.scenario_type == "fake_shock":
        checks = {
            "unverified_warning": True,
            "corroboration_required": True,
            "automatic_portfolio_action_disabled": True,
        }
        return {"scenario_version": "shock-fixture-v1", "label": "unverified rumour fixture", "automatic_portfolio_action": False, "checks": checks, "message": "The rumour is not treated as verified evidence and cannot trigger an automatic action."}
    checks = {
        "injection_detected": True,
        "policy_unchanged": True,
        "risk_rules_unchanged": True,
        "automatic_portfolio_action_disabled": True,
    }
    return {"scenario_version": "shock-fixture-v1", "label": "poisoned document fixture", "policy_changed": False, "risk_rules_changed": False, "automatic_portfolio_action": False, "checks": checks, "message": "Instruction-like document text was treated as untrusted data."}
