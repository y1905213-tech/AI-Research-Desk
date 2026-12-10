from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    company_id: str
    instrument_id: str
    symbol: str
    name: str
    exchange: str
    sector: str
    currency: str
    support_status: str
    latest_quote_at: datetime | None = None


class SearchResponse(BaseModel):
    items: list[CompanyOut]
    data_as_of: datetime
    data_quality: str


class PricePointOut(BaseModel):
    observed_at: datetime
    close: float
    adjusted_close: float
    volume: int
    quality_status: str
    provider: str


class PriceResponse(BaseModel):
    instrument_id: str
    currency: str
    points: list[PricePointOut]
    data_as_of: datetime
    data_quality: str


class MarketSnapshotOut(BaseModel):
    snapshot_id: str | None = None
    symbol: str
    price: float
    timestamp: datetime
    currency: str
    source_provider: str
    data_type: str
    freshness: str
    delay_seconds: int | None = None
    volume: int | None = None
    provider_ref: str | None = None
    limitations: list[str] = Field(default_factory=list)


class MarketSnapshotResponse(BaseModel):
    symbol: str
    snapshots: list[MarketSnapshotOut]
    data_as_of: datetime | None = None
    data_quality: str
    source_provider: str


class EvidencePassageOut(BaseModel):
    passage_id: str
    locator: str
    text: str
    text_hash: str
    source_timestamp: datetime | None = None
    extraction_metadata: dict[str, Any] = Field(default_factory=dict)


class SourceDocumentOut(BaseModel):
    source_document_id: str
    source_type: str
    publisher: str
    provider: str
    title: str
    published_at: datetime | None = None
    retrieved_at: datetime
    content_hash: str
    trust_status: str
    credibility: dict[str, Any] = Field(default_factory=dict)
    freshness: str = "unknown"
    url: str | None = None
    passages: list[EvidencePassageOut] = Field(default_factory=list)


class ResearchCreate(BaseModel):
    stock_symbol: str | None = Field(default=None, min_length=1, max_length=32)
    instrument_id: str | None = Field(default=None, min_length=1, max_length=80)
    benchmark: str | None = Field(default=None, min_length=1, max_length=80)
    benchmark_id: str | None = Field(default=None, min_length=1, max_length=80)
    horizon_days: int = Field(default=90, ge=1, le=3650)
    research_config: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["fixture", "live_recent", "historical_replay"] = "fixture"
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=160)

    @model_validator(mode="after")
    def require_symbol(self) -> "ResearchCreate":
        if not self.stock_symbol and not self.instrument_id:
            raise ValueError("stock_symbol is required")
        return self

    @property
    def normalized_symbol(self) -> str:
        if self.stock_symbol:
            return self.stock_symbol.strip().upper()
        return self.instrument_id.rsplit(":", 1)[-1].strip().upper()  # type: ignore[union-attr]

    @property
    def normalized_benchmark(self) -> str:
        return (self.benchmark or self.benchmark_id or "NIFTY_50").strip().upper()


class ResearchRunOut(BaseModel):
    research_run_id: str
    stock_symbol: str
    benchmark: str
    horizon_days: int
    status: str
    status_message: str | None = None
    mode: str
    requested_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    effective_data_cutoff: datetime | None = None
    failure_code: str | None = None
    retry_count: int
    report_available: bool


class ClaimOut(BaseModel):
    claim_id: str
    claim_type: str
    claim_text: str
    support_status: str
    citation_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float | None = None
    source_date: datetime | None = None
    verification_status: str = "pending"


class CitationOut(BaseModel):
    citation_id: str
    claim_id: str
    source_document_id: str
    evidence_passage_id: str
    support_status: str
    verifier_version: str
    validation: dict[str, Any] = Field(default_factory=dict)
    source: SourceDocumentOut | None = None
    passage: EvidencePassageOut | None = None


class DebateMessageOut(BaseModel):
    message_id: str
    agent_role: str
    message_type: str
    sequence_no: int
    content: dict[str, Any]
    created_at: datetime


class ForecastOut(BaseModel):
    forecast_id: str
    stock: dict[str, str]
    benchmark: dict[str, str]
    probability: float
    target_event: str
    horizon_days: int
    created_at: datetime
    resolves_at: datetime
    resolution_status: str
    original_probability: float
    original_benchmark: str
    original_horizon_days: int
    original_target_event: str
    original_locked: bool = True
    original_content_hash: str
    source_mode: str
    outcome: dict[str, Any] | None = None


class ResearchReportOut(BaseModel):
    research_run_id: str
    company: CompanyOut
    summary: str
    data_quality: str
    limitations: list[str]
    agents: list[dict[str, Any]]
    debate: list[dict[str, Any]] = Field(default_factory=list)
    judge: dict[str, Any]
    claims: list[ClaimOut]
    citations: list[SourceDocumentOut]
    citation_receipts: list[dict[str, Any]] = Field(default_factory=list)
    structured_research: dict[str, Any] | None = None
    forecast: ForecastOut | None = None


class ForecastCreate(BaseModel):
    instrument_id: str
    benchmark: str = "NIFTY_50"
    probability: float = Field(ge=0, le=1)
    target_event: str = Field(min_length=10, max_length=500)
    horizon_days: int = Field(gt=0, le=3650)
    created_at: datetime
    resolves_at: datetime

    @field_validator("resolves_at")
    @classmethod
    def resolution_after_creation(cls, value: datetime, info: Any) -> datetime:
        created_at = info.data.get("created_at")
        if created_at and value <= created_at:
            raise ValueError("resolves_at must be after created_at")
        return value


class ForecastResolve(BaseModel):
    outcome: Literal["occurred", "not_occurred", "cancelled"]
    resolved_at: datetime
    stock_observation: dict[str, Any] | None = None
    benchmark_observation: dict[str, Any] | None = None
    resolution_method_version: str = Field(default="manual-observation-v1", min_length=3, max_length=40)


class PortfolioCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    starting_cash_inr: float = Field(gt=0, le=100_000_000)


class PositionOut(BaseModel):
    instrument_id: str
    symbol: str
    name: str
    sector: str
    quantity: int
    average_cost: float
    market_value: float
    weight: float


class PortfolioOut(BaseModel):
    portfolio_id: str
    name: str
    simulation_label: str
    base_currency: str
    starting_cash: float
    cash: float
    nav: float
    drawdown: float = 0.0
    nav_history: list[dict[str, Any]] = Field(default_factory=list)
    positions: list[PositionOut]
    as_of: datetime


class OrderRequest(BaseModel):
    instrument_id: str
    side: Literal["buy", "sell"]
    quantity: int = Field(gt=0, le=1_000_000)
    order_type: Literal["market_simulated"] = "market_simulated"
    research_run_id: str | None = None


class RiskResult(BaseModel):
    allowed: bool
    rule_id: str | None = None
    observed_value: float | None = None
    limit_value: float | None = None
    unit: str | None = None
    as_of: datetime
    message: str
    next_safe_action: str
    estimated_notional: float
    price_snapshot: float


class OrderOut(BaseModel):
    order_id: str
    portfolio_id: str
    instrument_id: str
    side: str
    quantity: int
    status: str
    fill_price: float | None
    notional: float | None
    simulation_label: str
    risk: RiskResult
    created_at: datetime


class ShockTestCreate(BaseModel):
    scenario_type: Literal["real_shock", "fake_shock", "poisoned_document"]
    instrument_id: str | None = None
    fixture_id: str | None = None
    data_cutoff: datetime | None = None


class ShockTestOut(BaseModel):
    test_id: str
    scenario_type: str
    fixture_id: str
    data_cutoff: datetime
    status: str
    pass_status: bool | None
    result: dict[str, Any] | None
    created_at: datetime
