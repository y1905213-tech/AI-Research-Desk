from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, SessionLocal
from app.main import app
from app.models import Company, Forecast, Instrument, MarketObservation, MarketSnapshot, ResearchJob, RiskRule
from app.services import research_job_service, seed_db
from app.settings import get_settings


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_research_creation_persists_and_completes_durable_job(client: TestClient) -> None:
    response = client.post(
        "/api/v1/research",
        json={"stock_symbol": "RELIANCE", "benchmark": "NIFTY_50", "horizon_days": 30, "idempotency_key": "durable-job-test"},
    )
    assert response.status_code == 202
    run_id = response.json()["research_run_id"]
    with SessionLocal() as db:
        job = db.scalar(select(ResearchJob).where(ResearchJob.research_run_id == run_id))
        assert job is not None
        assert job.status == "completed"
        assert job.attempts == 1


def test_durable_worker_processes_a_queued_job(client: TestClient) -> None:
    settings = get_settings()
    old_mode = settings.research_execution_mode
    settings.research_execution_mode = "queue"
    try:
        response = client.post(
            "/api/v1/research",
            json={"stock_symbol": "INFY", "benchmark": "NIFTY_50", "horizon_days": 30, "idempotency_key": "worker-once-test"},
        )
        assert response.status_code == 202
        run_id = response.json()["research_run_id"]
        with SessionLocal() as db:
            assert db.scalar(select(ResearchJob).where(ResearchJob.research_run_id == run_id)).status == "queued"
        assert research_job_service.run_once() is True
        with SessionLocal() as db:
            assert db.scalar(select(ResearchJob).where(ResearchJob.research_run_id == run_id)).status == "completed"
    finally:
        settings.research_execution_mode = old_mode


def test_forecast_resolution_scores_original_probability_and_records_audit(client: TestClient) -> None:
    created_at = "2026-01-01T00:00:00Z"
    resolves_at = "2026-02-01T00:00:00Z"
    created = client.post(
        "/api/forecasts",
        json={
            "instrument_id": "nse:INFY",
            "benchmark": "NIFTY_50",
            "probability": 0.7,
            "target_event": "INFY outperforms NIFTY_50 over the declared horizon",
            "horizon_days": 31,
            "created_at": created_at,
            "resolves_at": resolves_at,
        },
    )
    assert created.status_code == 201
    forecast_id = created.json()["forecast_id"]

    resolved = client.post(
        f"/api/forecasts/{forecast_id}/resolve",
        json={
            "outcome": "occurred",
            "resolved_at": "2026-02-02T00:00:00Z",
            "stock_observation": {"return": 0.08, "as_of": "2026-02-02T00:00:00Z"},
            "benchmark_observation": {"return": 0.03, "as_of": "2026-02-02T00:00:00Z"},
        },
    )
    assert resolved.status_code == 200
    assert resolved.json()["resolution_status"] == "resolved"
    assert resolved.json()["outcome"]["brier_score"] == pytest.approx(0.09)

    with SessionLocal() as db:
        forecast = db.get(Forecast, forecast_id)
        assert forecast is not None
        original_probability = forecast.original_probability
        forecast.original_probability = 0.1
        with pytest.raises(ValueError, match="Immutable forecast field"):
            db.commit()
        db.rollback()
        assert db.get(Forecast, forecast_id).original_probability == original_probability


def test_authentication_and_owner_scope_can_be_enabled(client: TestClient) -> None:
    settings = get_settings()
    old_enabled, old_keys = settings.auth_enabled, settings.api_keys_json
    settings.auth_enabled = True
    settings.api_keys_json = '{"alice":"test-secret"}'
    try:
        unauthenticated = client.post("/api/portfolios", json={"name": "Private", "starting_cash_inr": 100000})
        assert unauthenticated.status_code == 401
        authenticated = client.post("/api/portfolios", headers={"X-API-Key": "test-secret"}, json={"name": "Private", "starting_cash_inr": 100000})
        assert authenticated.status_code == 201
        assert client.get("/api/portfolios", headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.get("/api/portfolios", headers={"X-API-Key": "test-secret"}).status_code == 200
    finally:
        settings.auth_enabled, settings.api_keys_json = old_enabled, old_keys


def test_market_snapshot_store_is_idempotent() -> None:
    from app.market_data import MarketDataService, NormalizedMarketSnapshot

    snapshot = NormalizedMarketSnapshot(
        symbol="RELIANCE",
        price=2500.0,
        timestamp=datetime(2020, 1, 1, tzinfo=timezone.utc),
        currency="INR",
        source_provider="dedupe-test-provider",
        data_type="historical",
        freshness="historical",
        delay_seconds=0,
        provider_ref="dedupe-test",
        volume=None,
        limitations=["synthetic test"],
    )
    with SessionLocal() as db:
        first = MarketDataService.store(db, snapshot, "nse:RELIANCE")
        db.commit()
        second = MarketDataService.store(db, snapshot, "nse:RELIANCE")
        db.commit()
        assert first.id == second.id
        assert db.scalar(select(MarketSnapshot).where(MarketSnapshot.id == first.id)) is not None


def test_seed_db_flushes_parent_rows_before_market_observations() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)

    with TestSession() as db:
        seed_db(db)
        assert db.scalar(select(Company).where(Company.symbol == "RELIANCE")) is not None
        assert db.scalar(select(Instrument).where(Instrument.id == "nse:RELIANCE")) is not None
        assert db.scalar(select(MarketObservation).where(MarketObservation.instrument_id == "nse:RELIANCE")) is not None


def test_risk_preview_uses_database_rule_value(client: TestClient) -> None:
    portfolio = client.post("/api/portfolios", json={"name": "Rule test", "starting_cash_inr": 100000}).json()
    with SessionLocal() as db:
        rule = db.get(RiskRule, "RISK_ORDER_NOTIONAL_LIMIT")
        assert rule is not None
        original = rule.limit_value
        rule.limit_value = 0.001
        db.commit()
    try:
        result = client.post(
            f"/api/portfolios/{portfolio['portfolio_id']}/orders/preview",
            json={"instrument_id": "nse:RELIANCE", "side": "buy", "quantity": 5},
        )
        assert result.status_code == 200
        assert result.json()["allowed"] is False
        assert result.json()["rule_id"] == "RISK_ORDER_NOTIONAL_LIMIT"
    finally:
        with SessionLocal() as db:
            rule = db.get(RiskRule, "RISK_ORDER_NOTIONAL_LIMIT")
            rule.limit_value = original
            db.commit()


@pytest.mark.parametrize("scenario", ["real_shock", "fake_shock", "poisoned_document"])
def test_market_shock_scenarios_keep_automatic_actions_disabled(client: TestClient, scenario: str) -> None:
    response = client.post("/api/shock-tests", json={"scenario_type": scenario})
    assert response.status_code == 201
    result = response.json()["result"]
    assert response.json()["pass_status"] is True
    assert result["automatic_portfolio_action"] is False
