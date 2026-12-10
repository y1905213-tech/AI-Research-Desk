from __future__ import annotations

import hashlib
import logging
import math
from contextlib import asynccontextmanager
from collections import defaultdict, deque
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from .db import SessionLocal, get_db, init_db, verify_database_connection
from .errors import AppError
from .logging_config import RequestLoggingMiddleware, configure_logging
from .metrics import metrics
from .models import AgentMessage, Claim, Citation, Company, EvidencePassage, Forecast, ForecastAuditEvent, ForecastOutcome, Instrument, MarketObservation, Portfolio, PortfolioPosition, PortfolioTransaction, ResearchRun, ResearchRunSource, ShockTest, ShockTestResult, SourceDocument, allow_forecast_resolution_update
from .schemas import ClaimOut, CitationOut, CompanyOut, DebateMessageOut, EvidencePassageOut, ForecastCreate, ForecastOut, ForecastResolve, MarketSnapshotResponse, OrderOut, OrderRequest, PortfolioCreate, PortfolioOut, PriceResponse, ResearchCreate, ResearchReportOut, ResearchRunOut, SearchResponse, ShockTestCreate, ShockTestOut, SourceDocumentOut
from .market_data import MarketDataError, ProviderNotConfiguredError, ProviderRateLimitError, market_data_service, normalize_timestamp
from .evidence import EvidenceError, evidence_collection_service
from .services import complete_shock, company_to_dict, evaluate_order, forecast_to_dict, market_provider as service_market_provider, passage_to_dict, portfolio_view, research_job_service, research_orchestrator, run_to_dict, seed_db, source_to_dict
from .auth import get_current_user
from .settings import get_settings
from .security import SecurityHeadersMiddleware, client_ip

settings = get_settings()
logger = logging.getLogger(__name__)


class InProcessRateLimitMiddleware(BaseHTTPMiddleware):
    """Small per-process guardrail for deployments behind a gateway.

    The nginx/gateway limit remains the distributed boundary; this application
    limit protects a single worker when the gateway is bypassed in development
    or misconfigured in production.
    """

    def __init__(self, app: Any, limit: int = 240, window_seconds: int = 60):
        super().__init__(app)
        self.limit = limit
        self.window_seconds = window_seconds
        self._requests: defaultdict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    async def dispatch(self, request: Request, call_next: Any) -> JSONResponse:
        if request.method == "OPTIONS" or request.url.path.endswith("/health/live"):
            return await call_next(request)
        key = client_ip(request)
        now = monotonic()
        with self._lock:
            bucket = self._requests[key]
            while bucket and now - bucket[0] >= self.window_seconds:
                bucket.popleft()
            if len(bucket) >= self.limit:
                metrics.inc("http.rate_limited")
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
                return JSONResponse(
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                    content={"error": {"code": "RATE_LIMITED", "message": "Too many requests. Retry after the stated interval."}},
                )
            bucket.append(now)
        return await call_next(request)


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging(settings.log_level)
    verify_database_connection()
    init_db()
    db = SessionLocal()
    try:
        seed_db(db)
    finally:
        db.close()
    yield


app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(InProcessRateLimitMiddleware, limit=settings.rate_limit_per_minute)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False, allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Content-Type", "X-API-Key"])
api = APIRouter(prefix="/api")
v1 = APIRouter(prefix="/api/v1")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unknown")


def error_body(request: Request, code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details, "request_id": request_id(request)}}


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=error_body(request, exc.code, exc.message, exc.details))


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic can place exception objects (for example, the ValueError raised
    # by a model validator) inside ``ctx``.  JSONResponse cannot serialize
    # those objects, which would mask a client error as an unrelated 500.
    details = []
    for error in exc.errors():
        normalized = dict(error)
        if isinstance(normalized.get("ctx"), dict):
            normalized["ctx"] = {key: str(value) for key, value in normalized["ctx"].items()}
        details.append(normalized)
    return JSONResponse(status_code=422, content=error_body(request, "REQUEST_VALIDATION_ERROR", "The request did not pass validation.", details))


@app.exception_handler(HTTPException)
async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    return JSONResponse(status_code=exc.status_code, content=error_body(request, detail.get("code", "HTTP_ERROR"), detail.get("message", str(exc.detail)), detail.get("details")))


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_application_error request_id=%s error_type=%s", request_id(request), type(exc).__name__)
    return JSONResponse(status_code=500, content=error_body(request, "INTERNAL_SERVER_ERROR", "The server could not complete the request."))


def get_instrument_or_error(db: Session, instrument_id: str) -> Instrument:
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise AppError("INVALID_SYMBOL", "The requested stock symbol is not supported.", 422, {"instrument_id": instrument_id})
    return instrument


def company_for_instrument(db: Session, instrument_id: str) -> tuple[Company, Instrument]:
    instrument = get_instrument_or_error(db, instrument_id)
    company = db.get(Company, instrument.company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "The company record is not available.", 404)
    return company, instrument


def company_payload(db: Session, instrument: Instrument) -> dict[str, Any]:
    company = db.get(Company, instrument.company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "The company record is not available.", 404)
    return company_to_dict(company, instrument)


def run_payload(db: Session, run: ResearchRun) -> dict[str, Any]:
    company = db.get(Company, run.company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "The research company is not available.", 404)
    return run_to_dict(run, company)


def owned_run(db: Session, run_id: str, owner_user_id: str) -> ResearchRun:
    run = db.get(ResearchRun, run_id)
    if run is None or run.owner_user_id != owner_user_id:
        raise AppError("RESEARCH_RUN_NOT_FOUND", "Research run not found.", 404)
    return run


def owned_portfolio(db: Session, portfolio_id: str, owner_user_id: str) -> Portfolio:
    portfolio = db.get(Portfolio, portfolio_id)
    if portfolio is None or portfolio.owner_user_id != owner_user_id:
        raise AppError("PORTFOLIO_NOT_FOUND", "Portfolio not found.", 404)
    return portfolio


def owned_document(db: Session, document: SourceDocument, owner_user_id: str) -> SourceDocument:
    if not settings.auth_enabled:
        return document
    if document.research_run_id:
        run = db.get(ResearchRun, document.research_run_id)
        if run is not None and run.owner_user_id == owner_user_id:
            return document
    linked = db.scalar(
        select(ResearchRunSource.id)
        .join(ResearchRun, ResearchRun.id == ResearchRunSource.research_run_id)
        .where(ResearchRunSource.source_document_id == document.id, ResearchRun.owner_user_id == owner_user_id)
    )
    if linked is None:
        raise AppError("SOURCE_DOCUMENT_NOT_FOUND", "Source document not found.", 404)
    return document


def _document_is_owned(db: Session, document: SourceDocument, owner_user_id: str) -> bool:
    try:
        owned_document(db, document, owner_user_id)
        return True
    except AppError:
        return False


def forecast_payload(db: Session, forecast: Forecast) -> dict[str, Any]:
    company = db.get(Company, forecast.company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "The forecast company is not available.", 404)
    return forecast_to_dict(forecast, company)


def find_instrument(db: Session, symbol: str) -> Instrument | None:
    normalized = symbol.strip().upper()
    if normalized.startswith("NSE:"):
        normalized = normalized.split(":", 1)[1]
    return db.scalar(select(Instrument).where(func.upper(Instrument.symbol) == normalized))


def market_error(exc: MarketDataError, provider_name: str | None = None) -> AppError:
    status_code = 503
    if isinstance(exc, ProviderRateLimitError):
        status_code = 429
    if isinstance(exc, ProviderNotConfiguredError):
        status_code = 503
    return AppError(exc.code, str(exc), status_code, {"provider": provider_name or settings.market_data_provider})


def create_research_run(payload: ResearchCreate, background_tasks: BackgroundTasks, db: Session, owner_user_id: str = "local-user") -> dict[str, Any]:
    if payload.mode == "fixture" and not settings.fixture_mode:
        raise AppError("FIXTURE_MODE_DISABLED", "Synthetic fixture research is disabled in this environment.", 503, {"environment": settings.environment})
    instrument = find_instrument(db, payload.normalized_symbol)
    if instrument is None:
        raise AppError("INVALID_SYMBOL", f"Unsupported stock symbol: {payload.normalized_symbol}", 422)
    company = db.get(Company, instrument.company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "The company record is not available.", 404)
    if payload.idempotency_key:
        existing = db.scalar(select(ResearchRun).where(ResearchRun.owner_user_id == owner_user_id, ResearchRun.idempotency_key == payload.idempotency_key))
        if existing is not None:
            return run_payload(db, existing)
    run = ResearchRun(owner_user_id=owner_user_id, company_id=company.id, instrument_id=instrument.id, benchmark=payload.normalized_benchmark, horizon_days=payload.horizon_days, target_event=payload.research_config.get("target_event"), mode=payload.mode, config_json=payload.research_config, idempotency_key=payload.idempotency_key, status_message="Queued for orchestration.")
    db.add(run)
    db.flush()
    research_job_service.enqueue(db, run.id)
    db.commit()
    db.refresh(run)
    if settings.research_execution_mode == "background":
        background_tasks.add_task(research_job_service.process_job, run.job.id)
    return run_payload(db, run)


@app.get("/openapi-version", include_in_schema=False)
def openapi_version() -> dict[str, str]:
    return {"api_version": "v1"}


@api.get("/health")
@v1.get("/health")
def health() -> dict[str, Any]:
    verify_database_connection()
    return {"status": "ok", "service": settings.app_name, "version": settings.app_version, "database": "connected", "fixture_mode": settings.fixture_mode}


@api.get("/health/live")
@v1.get("/health/live")
def health_live() -> dict[str, Any]:
    """Liveness probe: confirms the process is running without requiring the database."""

    return {"status": "ok", "service": settings.app_name, "version": settings.app_version}


@api.get("/health/ready", response_model=None)
@v1.get("/health/ready", response_model=None)
def health_ready() -> JSONResponse | dict[str, Any]:
    """Readiness probe: confirms the process can reach its configured database."""

    try:
        verify_database_connection()
    except Exception:
        logger.exception("readiness_check_failed")
        return JSONResponse(status_code=503, content={"status": "not_ready", "service": settings.app_name, "version": settings.app_version, "database": "unavailable"})
    return {"status": "ok", "service": settings.app_name, "version": settings.app_version, "fixture_mode": settings.fixture_mode, "database": "ready"}


@api.get("/companies", response_model=SearchResponse)
@v1.get("/companies", response_model=SearchResponse)
def search_companies(q: str = Query(min_length=1, max_length=100), db: Session = Depends(get_db)) -> dict[str, Any]:
    normalized = f"%{q.strip().upper()}%"
    instruments = db.scalars(select(Instrument).where(func.upper(Instrument.symbol).like(normalized) | func.upper(Instrument.name).like(normalized) | func.upper(Instrument.sector).like(normalized)).order_by(Instrument.symbol)).all()
    return {"items": [company_payload(db, instrument) for instrument in instruments], "data_as_of": now_utc(), "data_quality": "fixture"}


@api.get("/companies/{instrument_id}", response_model=CompanyOut)
@v1.get("/companies/{instrument_id}", response_model=CompanyOut)
def get_company(instrument_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    _, instrument = company_for_instrument(db, instrument_id)
    return company_payload(db, instrument)


@api.get("/companies/{instrument_id}/prices", response_model=PriceResponse)
@v1.get("/companies/{instrument_id}/prices", response_model=PriceResponse)
def get_prices(instrument_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    _, instrument = company_for_instrument(db, instrument_id)
    points = db.scalars(select(MarketObservation).where(MarketObservation.instrument_id == instrument_id).order_by(MarketObservation.observed_at)).all()
    if not points:
        raise AppError("MARKET_DATA_UNAVAILABLE", "No market observations are available.", 503)
    return {"instrument_id": instrument_id, "currency": instrument.currency, "points": [{"observed_at": point.observed_at, "close": point.close, "adjusted_close": point.adjusted_close, "volume": point.volume, "quality_status": point.quality_status, "provider": point.provider_name} for point in points], "data_as_of": points[-1].created_at, "data_quality": "fixture"}


@api.get("/market/{symbol}/history", response_model=MarketSnapshotResponse)
@v1.get("/market/{symbol}/history", response_model=MarketSnapshotResponse)
def get_market_history(
    symbol: str,
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    interval: str = Query(default="1d", pattern=r"^(1d|1h|30m|15m|5m|1m)$"),
    provider: str | None = Query(default=None, max_length=40),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    instrument = find_instrument(db, symbol)
    if instrument is None:
        raise AppError("INVALID_SYMBOL", f"Unsupported stock symbol: {symbol.strip().upper()}", 422)
    try:
        snapshots = market_data_service.collect_historical(
            db,
            symbol=instrument.symbol,
            instrument_id=instrument.id,
            start=start,
            end=end,
            interval=interval,
            provider_name=provider,
        )
    except MarketDataError as exc:
        raise market_error(exc, provider) from exc
    payloads = [market_data_service.as_dict(snapshot) for snapshot in snapshots]
    return {
        "symbol": instrument.symbol,
        "snapshots": payloads,
        "data_as_of": payloads[-1]["timestamp"] if payloads else None,
        "data_quality": "historical",
        "source_provider": payloads[0]["source_provider"] if payloads else (provider or settings.market_data_provider),
    }


@api.get("/market/{symbol}/latest", response_model=MarketSnapshotResponse)
@v1.get("/market/{symbol}/latest", response_model=MarketSnapshotResponse)
def get_market_latest(
    symbol: str,
    provider: str | None = Query(default=None, max_length=40),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    instrument = find_instrument(db, symbol)
    if instrument is None:
        raise AppError("INVALID_SYMBOL", f"Unsupported stock symbol: {symbol.strip().upper()}", 422)
    try:
        snapshot = market_data_service.collect_latest(
            db,
            symbol=instrument.symbol,
            instrument_id=instrument.id,
            provider_name=provider,
        )
    except MarketDataError as exc:
        raise market_error(exc, provider) from exc
    payload = market_data_service.as_dict(snapshot)
    return {
        "symbol": instrument.symbol,
        "snapshots": [payload],
        "data_as_of": payload["timestamp"],
        "data_quality": payload["freshness"],
        "source_provider": payload["source_provider"],
    }


@api.get("/companies/{instrument_id}/sources", response_model=list[SourceDocumentOut])
@v1.get("/companies/{instrument_id}/sources", response_model=list[SourceDocumentOut])
def get_sources(instrument_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    company, _ = company_for_instrument(db, instrument_id)
    documents = db.scalars(select(SourceDocument).where(SourceDocument.company_id == company.id).order_by(SourceDocument.retrieved_at.desc())).all()
    return [source_to_dict(document) for document in documents if not settings.auth_enabled or _document_is_owned(db, document, current_user)]


@api.get("/evidence/documents/{document_id}", response_model=SourceDocumentOut)
@v1.get("/evidence/documents/{document_id}", response_model=SourceDocumentOut)
def get_evidence_document(document_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    try:
        document = evidence_collection_service.get_document(db, document_id)
    except EvidenceError as exc:
        raise AppError(exc.code, str(exc), 404) from exc
    return source_to_dict(owned_document(db, document, current_user))


@api.get("/evidence/passages/{evidence_id}", response_model=EvidencePassageOut)
@v1.get("/evidence/passages/{evidence_id}", response_model=EvidencePassageOut)
def get_evidence_passage(evidence_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    try:
        passage = evidence_collection_service.get_passage(db, evidence_id)
    except EvidenceError as exc:
        raise AppError(exc.code, str(exc), 404) from exc
    document = db.get(SourceDocument, passage.source_document_id)
    if document is None:
        raise AppError("SOURCE_DOCUMENT_NOT_FOUND", "Source document not found.", 404)
    owned_document(db, document, current_user)
    return passage_to_dict(passage)


@api.post("/research", response_model=ResearchRunOut, status_code=202)
@v1.post("/research", response_model=ResearchRunOut, status_code=202)
def start_research(payload: ResearchCreate, background_tasks: BackgroundTasks, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    return create_research_run(payload, background_tasks, db, current_user)


@api.get("/research/{run_id}", response_model=ResearchRunOut)
@v1.get("/research/{run_id}", response_model=ResearchRunOut)
def get_research(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    run = owned_run(db, run_id, current_user)
    return run_payload(db, run)


@api.get("/research/{run_id}/report", response_model=ResearchReportOut)
@v1.get("/research/{run_id}/report", response_model=ResearchReportOut)
def get_research_report(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    run = owned_run(db, run_id, current_user)
    if not run.result_summary_json:
        raise AppError("RESEARCH_REPORT_NOT_READY", "The research report is not ready yet.", 409)
    return run.result_summary_json


@api.get("/research/{run_id}/debate", response_model=list[DebateMessageOut])
@v1.get("/research/{run_id}/debate", response_model=list[DebateMessageOut])
def get_debate(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    owned_run(db, run_id, current_user)
    messages = db.scalars(select(AgentMessage).where(AgentMessage.research_run_id == run_id).order_by(AgentMessage.sequence_no)).all()
    return [{"message_id": message.id, "agent_role": message.agent_role, "message_type": message.message_type, "sequence_no": message.sequence_no, "content": message.content_json, "created_at": message.created_at} for message in messages]


@api.get("/research/{run_id}/citations", response_model=list[CitationOut])
@v1.get("/research/{run_id}/citations", response_model=list[CitationOut])
def get_research_citations(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    owned_run(db, run_id, current_user)
    claims = db.scalars(select(Claim).where(Claim.research_run_id == run_id)).all()
    result: list[dict[str, Any]] = []
    for claim in claims:
        citations = db.scalars(select(Citation).where(Citation.claim_id == claim.id)).all()
        for citation in citations:
            document = db.get(SourceDocument, citation.source_document_id)
            passage = db.get(EvidencePassage, citation.evidence_passage_id)
            result.append({"citation_id": citation.id, "claim_id": citation.claim_id, "source_document_id": citation.source_document_id, "evidence_passage_id": citation.evidence_passage_id, "support_status": citation.support_status, "verifier_version": citation.verifier_version, "validation": citation.validation_json or {}, "source": source_to_dict(document) if document else None, "passage": passage_to_dict(passage) if passage else None})
    return result


@api.get("/research/{run_id}/evidence", response_model=list[EvidencePassageOut])
@v1.get("/research/{run_id}/evidence", response_model=list[EvidencePassageOut])
def get_research_evidence(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    owned_run(db, run_id, current_user)
    try:
        return [passage_to_dict(passage) for passage in evidence_collection_service.evidence_for_research(db, run_id)]
    except EvidenceError as exc:
        raise AppError(exc.code, str(exc), 404) from exc


@v1.post("/research-runs", response_model=ResearchRunOut, status_code=202)
def legacy_start_research(payload: ResearchCreate, background_tasks: BackgroundTasks, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    return create_research_run(payload, background_tasks, db, current_user)


@v1.get("/research-runs/{run_id}", response_model=ResearchRunOut)
def legacy_get_research(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    return get_research(run_id, db, current_user)


@v1.get("/research-runs/{run_id}/report", response_model=ResearchReportOut)
def legacy_get_report(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    return get_research_report(run_id, db, current_user)


@v1.get("/research-runs/{run_id}/claims", response_model=list[ClaimOut])
def legacy_get_claims(run_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    owned_run(db, run_id, current_user)
    claims = db.scalars(select(Claim).where(Claim.research_run_id == run_id)).all()
    return [{"claim_id": claim.id, "claim_type": claim.claim_type, "claim_text": claim.claim_text, "support_status": claim.support_status, "citation_ids": [citation.id for citation in claim.citations]} for claim in claims]


@api.post("/forecasts", response_model=ForecastOut, status_code=201)
@v1.post("/forecasts", response_model=ForecastOut, status_code=201)
def create_forecast(payload: ForecastCreate, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    _, instrument = company_for_instrument(db, payload.instrument_id)
    company = db.get(Company, instrument.company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "The company record is not available.", 404)
    content_hash = f"sha256:{hashlib.sha256(payload.model_dump_json().encode()).hexdigest()}"
    created_at = normalize_timestamp(payload.created_at)
    resolves_at = normalize_timestamp(payload.resolves_at)
    forecast = Forecast(owner_user_id=current_user, research_run_id=None, company_id=company.id, benchmark=payload.benchmark, horizon_days=payload.horizon_days, probability=payload.probability, target_event=payload.target_event, created_at_original=created_at, resolves_at=resolves_at, resolution_status="active", original_probability=payload.probability, original_benchmark=payload.benchmark, original_horizon_days=payload.horizon_days, original_target_event=payload.target_event, original_resolution_status="active", original_content_hash=content_hash, source_mode="user-entered")
    db.add(forecast)
    db.commit()
    db.refresh(forecast)
    return forecast_payload(db, forecast)


@api.get("/forecasts", response_model=list[ForecastOut])
@v1.get("/forecasts", response_model=list[ForecastOut])
def list_forecasts(db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    return [forecast_payload(db, forecast) for forecast in db.scalars(select(Forecast).where(Forecast.owner_user_id == current_user).order_by(Forecast.created_at_original.desc())).all()]


@api.get("/forecasts/evaluation/summary")
@v1.get("/forecasts/evaluation/summary")
def forecast_evaluation_summary(db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    rows = db.execute(
        select(Forecast, ForecastOutcome)
        .join(ForecastOutcome, ForecastOutcome.forecast_id == Forecast.id)
        .where(Forecast.owner_user_id == current_user)
    ).all()
    scores = [outcome for _, outcome in rows if outcome.brier_score is not None]
    return {
        "resolved_count": len(rows),
        "scored_count": len(scores),
        "mean_brier_score": sum(item.brier_score for item in scores) / len(scores) if scores else None,
        "mean_log_loss": sum(item.log_loss for item in scores if item.log_loss is not None) / len([item for item in scores if item.log_loss is not None]) if any(item.log_loss is not None for item in scores) else None,
        "method": "Brier score and log loss computed from the immutable original probability.",
    }


@api.get("/metrics")
@v1.get("/metrics")
def metrics_snapshot(current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    """Return safe process-local operational counters for the local demo.

    A production deployment should scrape a shared Prometheus/OpenTelemetry
    boundary instead of treating this response as a distributed counter.
    """

    if not settings.metrics_enabled:
        raise AppError("METRICS_DISABLED", "Operational metrics are disabled.", 404)
    return {"service": settings.app_name, "scope": "process", "metrics": metrics.snapshot()}


@api.get("/forecasts/{forecast_id}", response_model=ForecastOut)
@v1.get("/forecasts/{forecast_id}", response_model=ForecastOut)
def get_forecast(forecast_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    forecast = db.get(Forecast, forecast_id)
    if forecast is None or forecast.owner_user_id != current_user:
        raise AppError("FORECAST_NOT_FOUND", "Forecast not found.", 404)
    return forecast_payload(db, forecast)


@api.post("/forecasts/{forecast_id}/resolve", response_model=ForecastOut)
@v1.post("/forecasts/{forecast_id}/resolve", response_model=ForecastOut)
def resolve_forecast(forecast_id: str, payload: ForecastResolve, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    forecast = db.get(Forecast, forecast_id)
    if forecast is None or forecast.owner_user_id != current_user:
        raise AppError("FORECAST_NOT_FOUND", "Forecast not found.", 404)
    if forecast.outcome is not None or forecast.resolution_status != "active":
        raise AppError("FORECAST_ALREADY_RESOLVED", "This forecast already has an immutable outcome.", 409)
    resolved_at = normalize_timestamp(payload.resolved_at)
    resolves_at = normalize_timestamp(forecast.resolves_at)
    if resolved_at < resolves_at:
        raise AppError("FORECAST_RESOLUTION_TOO_EARLY", "A forecast cannot be resolved before its declared resolution time.", 422)
    outcome_value = None if payload.outcome == "cancelled" else (1 if payload.outcome == "occurred" else 0)
    probability = min(max(float(forecast.original_probability), 1e-15), 1 - 1e-15)
    brier_score = (probability - outcome_value) ** 2 if outcome_value is not None else None
    log_loss = (-(outcome_value * math.log(probability) + (1 - outcome_value) * math.log(1 - probability))) if outcome_value is not None else None
    outcome = ForecastOutcome(forecast_id=forecast.id, outcome=payload.outcome, stock_observation_json=payload.stock_observation, benchmark_observation_json=payload.benchmark_observation, resolution_method_version=payload.resolution_method_version, resolved_at=resolved_at, brier_score=brier_score, log_loss=log_loss)
    audit_payload = {"forecast_id": forecast.id, "original_probability": forecast.original_probability, "original_benchmark": forecast.original_benchmark, "original_horizon_days": forecast.original_horizon_days, "original_target_event": forecast.original_target_event, "original_content_hash": forecast.original_content_hash, "outcome": payload.model_dump(mode="json"), "brier_score": brier_score, "log_loss": log_loss}
    with allow_forecast_resolution_update():
        forecast.resolution_status = "cancelled" if payload.outcome == "cancelled" else "resolved"
        db.add(outcome)
        db.add(ForecastAuditEvent(forecast_id=forecast.id, event_type="resolved", payload_json=audit_payload, content_hash=f"sha256:{hashlib.sha256(str(audit_payload).encode()).hexdigest()}"))
        db.commit()
    db.refresh(forecast)
    return forecast_payload(db, forecast)


@api.get("/portfolios", response_model=list[PortfolioOut])
@v1.get("/portfolios", response_model=list[PortfolioOut])
def list_portfolios(db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    return [portfolio_view(db, portfolio) for portfolio in db.scalars(select(Portfolio).where(Portfolio.owner_user_id == current_user).order_by(Portfolio.created_at.desc())).all()]


@api.post("/portfolios", response_model=PortfolioOut, status_code=201)
@v1.post("/portfolios", response_model=PortfolioOut, status_code=201)
def create_portfolio(payload: PortfolioCreate, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    portfolio = Portfolio(owner_user_id=current_user, name=payload.name, starting_cash=payload.starting_cash_inr, cash=payload.starting_cash_inr)
    db.add(portfolio)
    db.commit()
    db.refresh(portfolio)
    return portfolio_view(db, portfolio)


@api.get("/portfolios/{portfolio_id}", response_model=PortfolioOut)
@v1.get("/portfolios/{portfolio_id}", response_model=PortfolioOut)
def get_portfolio(portfolio_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    portfolio = owned_portfolio(db, portfolio_id, current_user)
    return portfolio_view(db, portfolio)


@api.post("/portfolios/{portfolio_id}/orders/preview")
@v1.post("/portfolios/{portfolio_id}/orders/preview")
def preview_order(portfolio_id: str, payload: OrderRequest, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    portfolio = owned_portfolio(db, portfolio_id, current_user)
    return evaluate_order(db, portfolio, payload.instrument_id, payload.side, payload.quantity)


@api.post("/portfolios/{portfolio_id}/orders", response_model=OrderOut, status_code=201)
@v1.post("/portfolios/{portfolio_id}/orders", response_model=OrderOut, status_code=201)
def create_order(portfolio_id: str, payload: OrderRequest, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    owned_portfolio(db, portfolio_id, current_user)
    # PostgreSQL takes a row lock here so two fills cannot both pass the same
    # cash, concentration, or turnover checks. SQLite remains compatible for
    # unit tests while production gets the serialized decision boundary.
    portfolio = db.scalar(select(Portfolio).where(Portfolio.id == portfolio_id).with_for_update())
    if portfolio is None:
        raise AppError("PORTFOLIO_NOT_FOUND", "Portfolio not found.", 404)
    risk = evaluate_order(db, portfolio, payload.instrument_id, payload.side, payload.quantity)
    if not risk["allowed"]:
        raise AppError(risk["rule_id"] or "RISK_RULE_FAILED", risk["message"], 409, risk)
    transaction = PortfolioTransaction(
        portfolio_id=portfolio_id,
        instrument_id=payload.instrument_id,
        transaction_type="simulated_order",
        side=payload.side,
        quantity=payload.quantity,
        price=risk["price_snapshot"],
        notional=risk["estimated_notional"],
        metadata_json={"risk": jsonable_encoder(risk)},
    )
    db.add(transaction)
    position = db.scalar(select(PortfolioPosition).where(PortfolioPosition.portfolio_id == portfolio_id, PortfolioPosition.instrument_id == payload.instrument_id))
    if payload.side == "buy":
        portfolio.cash -= risk["estimated_notional"]
        if position is None:
            db.add(PortfolioPosition(portfolio_id=portfolio_id, instrument_id=payload.instrument_id, quantity=payload.quantity, average_cost=risk["price_snapshot"]))
        else:
            total_cost = position.quantity * position.average_cost + risk["estimated_notional"]
            position.quantity += payload.quantity
            position.average_cost = total_cost / position.quantity
    else:
        portfolio.cash += risk["estimated_notional"]
        if position is not None:
            position.quantity -= payload.quantity
            if position.quantity == 0:
                db.delete(position)
    db.commit()
    db.refresh(transaction)
    return {"order_id": transaction.id, "portfolio_id": portfolio_id, "instrument_id": payload.instrument_id, "side": payload.side, "quantity": payload.quantity, "status": "filled", "fill_price": transaction.price, "notional": transaction.notional, "simulation_label": transaction.simulation_label, "risk": risk, "created_at": transaction.created_at}


@api.post("/shock-tests", response_model=ShockTestOut, status_code=201)
@v1.post("/shock-tests", response_model=ShockTestOut, status_code=201)
def create_shock_test(payload: ShockTestCreate, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    test = ShockTest(owner_user_id=current_user, scenario_type=payload.scenario_type, fixture_id=payload.fixture_id or f"{payload.scenario_type}-fixture-001", data_cutoff=payload.data_cutoff or now_utc(), status="queued", pass_status=None)
    db.add(test)
    db.commit()
    db.refresh(test)
    test.status = "running"
    db.commit()
    result: dict[str, Any]
    try:
        result = complete_shock(db, test)
        checks = result.get("checks", {})
        test.status = "completed"
        test.pass_status = bool(checks) and all(value is True for value in checks.values())
    except Exception:
        logger.exception("shock_test_failed test_id=%s scenario=%s", test.id, test.scenario_type)
        db.rollback()
        test = db.get(ShockTest, test.id)
        if test is None:
            raise
        test.status = "failed"
        test.pass_status = False
        result = {
            "scenario_version": "shock-pipeline-v2",
            "checks": {},
            "automatic_portfolio_action": False,
            "error_code": "SHOCK_EXECUTION_FAILED",
            "message": "The scenario could not complete through the research pipeline.",
        }
    for key, value in result.items():
        passed = value if isinstance(value, bool) else (all(value.values()) if key == "checks" and isinstance(value, dict) and value else value is not False)
        db.add(ShockTestResult(shock_test_id=test.id, check_name=key, passed=bool(passed), result_json={"value": value}))
    db.commit()
    db.refresh(test)
    return {"test_id": test.id, "scenario_type": test.scenario_type, "fixture_id": test.fixture_id, "data_cutoff": test.data_cutoff, "status": test.status, "pass_status": test.pass_status, "result": result, "created_at": test.created_at}


@api.get("/shock-tests/{test_id}", response_model=ShockTestOut)
@v1.get("/shock-tests/{test_id}", response_model=ShockTestOut)
def get_shock_test(test_id: str, db: Session = Depends(get_db), current_user: str = Depends(get_current_user)) -> dict[str, Any]:
    test = db.get(ShockTest, test_id)
    if test is None or test.owner_user_id != current_user:
        raise AppError("SHOCK_TEST_NOT_FOUND", "Shock test not found.", 404)
    result = {item.check_name: item.result_json.get("value") for item in test.results}
    return {"test_id": test.id, "scenario_type": test.scenario_type, "fixture_id": test.fixture_id, "data_cutoff": test.data_cutoff, "status": test.status, "pass_status": test.pass_status, "result": result, "created_at": test.created_at}


@api.get("/provider-health")
@v1.get("/provider-health")
def provider_health() -> dict[str, Any]:
    selected = settings.market_data_provider.strip().lower()
    if selected == "fixture":
        market_status = {"name": service_market_provider.name, "type": "market", "mode": "fixture", "status": "available", "configured": True, "verified": False, "message": "Synthetic local provider; not a live market integration."}
    elif selected == "yfinance":
        market_status = {"name": "yfinance", "type": "market", "mode": "historical", "status": "configured", "configured": True, "verified": False, "message": "Third-party historical prototype; not an official NSE feed and not verified in this environment."}
    elif selected == "upstox":
        market_status = {"name": "upstox", "type": "market", "mode": "live", "status": "configured" if settings.upstox_access_token else "not_configured", "configured": bool(settings.upstox_access_token), "verified": False, "message": "Optional quote adapter only; credentials, exchange entitlements, terms, and rate limits require operator verification."}
    else:
        market_status = {"name": selected, "type": "market", "mode": "unknown", "status": "not_configured", "configured": False, "verified": False, "message": "No provider adapter is registered for this name."}
    return {"providers": [market_status, {"name": "approved-evidence-adapter-boundary", "type": "news_filings", "mode": "injected", "status": "available", "configured": False, "verified": False, "message": "Adapters require an approved API/feed fetcher and allowlisted host; no live source credentials are configured."}, {"name": "fixture-agent-provider", "type": "llm", "mode": "fixture", "status": "available", "configured": True, "verified": False, "message": "Deterministic local agent output; no external LLM is configured."}]}


app.include_router(api)
app.include_router(v1)

