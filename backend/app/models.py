from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator

from sqlalchemy import JSON, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, event, inspect
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


_forecast_resolution_update_allowed: ContextVar[bool] = ContextVar(
    "forecast_resolution_update_allowed",
    default=False,
)


@contextmanager
def allow_forecast_resolution_update() -> Iterator[None]:
    """Authorize the resolver service to change only resolution status."""

    token = _forecast_resolution_update_allowed.set(True)
    try:
        yield
    finally:
        _forecast_resolution_update_allowed.reset(token)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    from uuid import uuid4

    return str(uuid4())


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)


class Company(TimestampMixin, Base):
    __tablename__ = "companies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    symbol: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    exchange: Mapped[str] = mapped_column(String(10), default="NSE")
    sector: Mapped[str] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    support_status: Mapped[str] = mapped_column(String(30), default="supported")
    latest_quote_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    instruments: Mapped[list[Instrument]] = relationship(back_populates="company", cascade="all, delete-orphan")
    research_runs: Mapped[list[ResearchRun]] = relationship(back_populates="company")


class Instrument(TimestampMixin, Base):
    """Provider-neutral exchange instrument retained for frontend compatibility."""

    __tablename__ = "instruments"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(200))
    exchange: Mapped[str] = mapped_column(String(10))
    sector: Mapped[str] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    support_status: Mapped[str] = mapped_column(String(30), default="supported")
    latest_quote_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    company: Mapped[Company] = relationship(back_populates="instruments")
    market_snapshots: Mapped[list[MarketSnapshot]] = relationship(back_populates="instrument", cascade="all, delete-orphan")


class MarketObservation(TimestampMixin, Base):
    __tablename__ = "market_observations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="RESTRICT"), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    close: Mapped[float] = mapped_column(Float)
    adjusted_close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int] = mapped_column(Integer)
    quality_status: Mapped[str] = mapped_column(String(30), default="fixture")
    provider_name: Mapped[str] = mapped_column(String(80), default="fixture-market-provider")
    provider_ref: Mapped[str] = mapped_column(String(160))

    __table_args__ = (Index("ix_market_observations_instrument_observed", "instrument_id", "observed_at"),)


class MarketSnapshot(TimestampMixin, Base):
    """Normalized provider output retained with explicit freshness metadata.

    This is deliberately separate from the legacy ``market_observations`` table:
    the new service needs to preserve provider, data type, freshness, and
    limitations without changing the existing frontend contract.
    """

    __tablename__ = "market_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="RESTRICT"), index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    price: Mapped[float] = mapped_column(Float)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    source_provider: Mapped[str] = mapped_column(String(80))
    data_type: Mapped[str] = mapped_column(String(30))
    freshness: Mapped[str] = mapped_column(String(30))
    delay_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    limitations_json: Mapped[list[str]] = mapped_column(JSON, default=list)

    instrument: Mapped[Instrument] = relationship(back_populates="market_snapshots")

    __table_args__ = (
        CheckConstraint("price > 0", name="ck_market_snapshot_price_positive"),
        CheckConstraint("data_type IN ('historical','live','delayed')", name="ck_market_snapshot_data_type"),
        CheckConstraint("freshness IN ('fresh','delayed','historical','stale','unavailable')", name="ck_market_snapshot_freshness"),
        Index("ix_market_snapshots_symbol_timestamp", "symbol", "timestamp"),
        Index("ix_market_snapshots_instrument_timestamp", "instrument_id", "timestamp"),
        UniqueConstraint("instrument_id", "source_provider", "timestamp", "data_type", name="uq_market_snapshot_observation"),
    )


class ResearchRun(TimestampMixin, Base):
    __tablename__ = "research_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(80), default="local-user", index=True)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), index=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="RESTRICT"), index=True)
    benchmark: Mapped[str] = mapped_column(String(80))
    horizon_days: Mapped[int] = mapped_column(Integer)
    target_event: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    mode: Mapped[str] = mapped_column(String(40), default="fixture")
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_data_cutoff: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)

    company: Mapped[Company] = relationship(back_populates="research_runs")
    source_documents: Mapped[list[SourceDocument]] = relationship(back_populates="research_run", cascade="all, delete-orphan")
    claims: Mapped[list[Claim]] = relationship(back_populates="research_run", cascade="all, delete-orphan")
    agent_messages: Mapped[list[AgentMessage]] = relationship(back_populates="research_run", cascade="all, delete-orphan")
    forecasts: Mapped[list[Forecast]] = relationship(back_populates="research_run")
    source_links: Mapped[list[ResearchRunSource]] = relationship(back_populates="research_run", cascade="all, delete-orphan")
    job: Mapped[ResearchJob | None] = relationship(back_populates="research_run", uselist=False, cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("status IN ('queued','collecting_data','researching','debating','validating','completed','failed')", name="ck_research_run_status"),
        CheckConstraint("horizon_days BETWEEN 1 AND 3650", name="ck_research_run_horizon"),
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_research_run_owner_idempotency"),
        Index("ix_research_runs_status_requested", "status", "requested_at"),
    )


class ResearchJob(TimestampMixin, Base):
    __tablename__ = "research_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    research_run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    research_run: Mapped[ResearchRun] = relationship(back_populates="job")

    __table_args__ = (
        CheckConstraint("status IN ('queued','running','completed','failed')", name="ck_research_job_status"),
        Index("ix_research_jobs_status_available", "status", "available_at"),
    )


class SourceDocument(TimestampMixin, Base):
    __tablename__ = "source_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    research_run_id: Mapped[str | None] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=True, index=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=True, index=True)
    source_type: Mapped[str] = mapped_column(String(40))
    publisher: Mapped[str] = mapped_column(String(160))
    provider_name: Mapped[str] = mapped_column(String(80))
    provider_ref: Mapped[str] = mapped_column(String(160))
    title: Mapped[str] = mapped_column(String(240))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    content_hash: Mapped[str] = mapped_column(String(80), index=True)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    trust_status: Mapped[str] = mapped_column(String(30), default="fixture")
    credibility_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    content_text: Mapped[str] = mapped_column(Text)

    research_run: Mapped[ResearchRun | None] = relationship(back_populates="source_documents")
    research_links: Mapped[list[ResearchRunSource]] = relationship(back_populates="source_document", cascade="all, delete-orphan")
    passages: Mapped[list[EvidencePassage]] = relationship(back_populates="source_document", cascade="all, delete-orphan")
    citations: Mapped[list[Citation]] = relationship(back_populates="source_document")


class ResearchRunSource(TimestampMixin, Base):
    __tablename__ = "research_run_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    research_run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), index=True)
    source_document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id", ondelete="RESTRICT"), index=True)

    research_run: Mapped[ResearchRun] = relationship(back_populates="source_links")
    source_document: Mapped[SourceDocument] = relationship(back_populates="research_links")

    __table_args__ = (UniqueConstraint("research_run_id", "source_document_id", name="uq_research_run_source"),)


class EvidencePassage(TimestampMixin, Base):
    __tablename__ = "evidence_passages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    source_document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"), index=True)
    locator: Mapped[str] = mapped_column(String(160))
    text: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(String(80), index=True)
    source_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    extraction_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    source_document: Mapped[SourceDocument] = relationship(back_populates="passages")
    citations: Mapped[list[Citation]] = relationship(back_populates="evidence_passage")


class Claim(TimestampMixin, Base):
    __tablename__ = "claims"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    research_run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), index=True)
    claim_type: Mapped[str] = mapped_column(String(30))
    claim_text: Mapped[str] = mapped_column(Text)
    support_status: Mapped[str] = mapped_column(String(30), default="pending")
    evidence_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_status: Mapped[str] = mapped_column(String(30), default="pending")

    research_run: Mapped[ResearchRun] = relationship(back_populates="claims")
    citations: Mapped[list[Citation]] = relationship(back_populates="claim", cascade="all, delete-orphan")


class Citation(TimestampMixin, Base):
    __tablename__ = "citations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    source_document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id", ondelete="RESTRICT"), index=True)
    evidence_passage_id: Mapped[str] = mapped_column(ForeignKey("evidence_passages.id", ondelete="RESTRICT"), index=True)
    support_status: Mapped[str] = mapped_column(String(30), default="pending")
    verifier_version: Mapped[str] = mapped_column(String(40), default="fixture-verifier-v1")
    support_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    claim: Mapped[Claim] = relationship(back_populates="citations")
    source_document: Mapped[SourceDocument] = relationship(back_populates="citations")
    evidence_passage: Mapped[EvidencePassage] = relationship(back_populates="citations")

    __table_args__ = (UniqueConstraint("claim_id", "evidence_passage_id", name="uq_citation_claim_passage"),)


class AgentMessage(TimestampMixin, Base):
    __tablename__ = "agent_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    research_run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), index=True)
    agent_role: Mapped[str] = mapped_column(String(60))
    message_type: Mapped[str] = mapped_column(String(40))
    sequence_no: Mapped[int] = mapped_column(Integer, default=0)
    content_json: Mapped[dict[str, Any]] = mapped_column(JSON)

    research_run: Mapped[ResearchRun] = relationship(back_populates="agent_messages")

    __table_args__ = (Index("ix_agent_messages_run_sequence", "research_run_id", "sequence_no"),)


class Forecast(TimestampMixin, Base):
    __tablename__ = "forecasts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(80), default="local-user", index=True)
    research_run_id: Mapped[str | None] = mapped_column(ForeignKey("research_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), index=True)
    benchmark: Mapped[str] = mapped_column(String(80))
    horizon_days: Mapped[int] = mapped_column(Integer)
    probability: Mapped[float] = mapped_column(Float)
    target_event: Mapped[str] = mapped_column(Text)
    created_at_original: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolves_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolution_status: Mapped[str] = mapped_column(String(30), default="active")
    original_probability: Mapped[float] = mapped_column(Float)
    original_benchmark: Mapped[str] = mapped_column(String(80))
    original_horizon_days: Mapped[int] = mapped_column(Integer)
    original_target_event: Mapped[str] = mapped_column(Text)
    original_resolution_status: Mapped[str] = mapped_column(String(30), default="active")
    original_content_hash: Mapped[str] = mapped_column(String(80))
    source_mode: Mapped[str] = mapped_column(String(30), default="user-entered")

    research_run: Mapped[ResearchRun | None] = relationship(back_populates="forecasts")
    outcome: Mapped[ForecastOutcome | None] = relationship(back_populates="forecast", uselist=False, cascade="all, delete-orphan")
    audit_events: Mapped[list[ForecastAuditEvent]] = relationship(back_populates="forecast", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("probability >= 0 AND probability <= 1", name="ck_forecast_probability"),
        CheckConstraint("horizon_days > 0", name="ck_forecast_horizon"),
        CheckConstraint("resolution_status IN ('active','resolved','unresolved','cancelled')", name="ck_forecast_resolution_status"),
        Index("ix_forecasts_company_created", "company_id", "created_at_original"),
    )


class ForecastOutcome(TimestampMixin, Base):
    __tablename__ = "forecast_outcomes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    forecast_id: Mapped[str] = mapped_column(ForeignKey("forecasts.id", ondelete="CASCADE"), unique=True, index=True)
    outcome: Mapped[str] = mapped_column(String(20))
    stock_observation_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    benchmark_observation_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    resolution_method_version: Mapped[str] = mapped_column(String(40))
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    brier_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    log_loss: Mapped[float | None] = mapped_column(Float, nullable=True)

    forecast: Mapped[Forecast] = relationship(back_populates="outcome")


class ForecastAuditEvent(TimestampMixin, Base):
    __tablename__ = "forecast_audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    forecast_id: Mapped[str] = mapped_column(ForeignKey("forecasts.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(30))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(80))

    forecast: Mapped[Forecast] = relationship(back_populates="audit_events")

    __table_args__ = (Index("ix_forecast_audit_events_forecast_created", "forecast_id", "created_at"),)


@event.listens_for(Forecast, "before_update")
def prevent_forecast_original_mutation(_mapper: Any, _connection: Any, target: Forecast) -> None:
    """Keep the published forecast contract append-only after insertion.

    The duplicated ``original_*`` columns are an audit receipt, not a loophole
    for mutating the public contract.  Resolution is the only permitted update
    and is explicitly authorized by the resolver service.
    """

    state = inspect(target)
    for field_name in (
        "owner_user_id",
        "research_run_id",
        "company_id",
        "benchmark",
        "horizon_days",
        "probability",
        "target_event",
        "created_at_original",
        "resolves_at",
        "source_mode",
        "original_probability",
        "original_benchmark",
        "original_horizon_days",
        "original_target_event",
        "original_resolution_status",
        "original_content_hash",
    ):
        if state.attrs[field_name].history.has_changes():
            raise ValueError(f"Immutable forecast field cannot be changed: {field_name}")

    if state.attrs["resolution_status"].history.has_changes() and not _forecast_resolution_update_allowed.get():
        raise ValueError("Immutable forecast field cannot be changed: resolution_status")


class Portfolio(TimestampMixin, Base):
    __tablename__ = "portfolios"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(80), default="local-user", index=True)
    name: Mapped[str] = mapped_column(String(160))
    base_currency: Mapped[str] = mapped_column(String(10), default="INR")
    starting_cash: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(30), default="active")

    positions: Mapped[list[PortfolioPosition]] = relationship(back_populates="portfolio", cascade="all, delete-orphan")
    transactions: Mapped[list[PortfolioTransaction]] = relationship(back_populates="portfolio", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("starting_cash > 0", name="ck_portfolio_starting_cash_positive"),
        CheckConstraint("cash >= 0", name="ck_portfolio_cash_non_negative"),
    )


class PortfolioPosition(TimestampMixin, Base):
    __tablename__ = "portfolio_positions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    portfolio_id: Mapped[str] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"), index=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="RESTRICT"), index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    average_cost: Mapped[float] = mapped_column(Float, default=0)

    portfolio: Mapped[Portfolio] = relationship(back_populates="positions")

    __table_args__ = (UniqueConstraint("portfolio_id", "instrument_id", name="uq_portfolio_position_instrument"), CheckConstraint("quantity >= 0", name="ck_portfolio_position_quantity"))


class PortfolioTransaction(TimestampMixin, Base):
    __tablename__ = "portfolio_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    portfolio_id: Mapped[str] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"), index=True)
    instrument_id: Mapped[str | None] = mapped_column(ForeignKey("instruments.id", ondelete="RESTRICT"), nullable=True, index=True)
    transaction_type: Mapped[str] = mapped_column(String(40))
    side: Mapped[str | None] = mapped_column(String(10), nullable=True)
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    notional: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="recorded")
    simulation_label: Mapped[str] = mapped_column(String(160), default="simulated / educational")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    portfolio: Mapped[Portfolio] = relationship(back_populates="transactions")


class RiskRule(TimestampMixin, Base):
    __tablename__ = "risk_rules"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    description: Mapped[str] = mapped_column(Text)
    limit_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    active: Mapped[bool] = mapped_column(default=True)


class RiskAuditEvent(TimestampMixin, Base):
    __tablename__ = "risk_audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(80), index=True)
    portfolio_id: Mapped[str | None] = mapped_column(ForeignKey("portfolios.id", ondelete="SET NULL"), nullable=True, index=True)
    instrument_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decision: Mapped[str] = mapped_column(String(20))
    rule_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    __table_args__ = (Index("ix_risk_audit_events_portfolio_created", "portfolio_id", "created_at"),)


class PortfolioNavSnapshot(TimestampMixin, Base):
    __tablename__ = "portfolio_nav_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    portfolio_id: Mapped[str] = mapped_column(ForeignKey("portfolios.id", ondelete="CASCADE"), index=True)
    nav: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    drawdown: Mapped[float] = mapped_column(Float, default=0.0)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ShockTest(TimestampMixin, Base):
    __tablename__ = "shock_tests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(80), default="local-user", index=True)
    scenario_type: Mapped[str] = mapped_column(String(40))
    fixture_id: Mapped[str] = mapped_column(String(100))
    data_cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(30), default="queued")
    pass_status: Mapped[bool | None] = mapped_column(nullable=True)

    results: Mapped[list[ShockTestResult]] = relationship(back_populates="shock_test", cascade="all, delete-orphan")


class ShockTestResult(TimestampMixin, Base):
    __tablename__ = "shock_test_results"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    shock_test_id: Mapped[str] = mapped_column(ForeignKey("shock_tests.id", ondelete="CASCADE"), index=True)
    check_name: Mapped[str] = mapped_column(String(100))
    passed: Mapped[bool] = mapped_column()
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    shock_test: Mapped[ShockTest] = relationship(back_populates="results")


# Backwards-compatible names for the first vertical slice.
Position = PortfolioPosition
SimulatedOrder = PortfolioTransaction
