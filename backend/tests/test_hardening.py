from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, SessionLocal
from app import main as main_module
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


def test_complete_research_to_risk_and_shock_workflow(client: TestClient) -> None:
    search = client.get("/api/v1/companies", params={"q": "RELIANCE"})
    assert search.status_code == 200
    instrument = search.json()["items"][0]
    instrument_id = instrument["instrument_id"]

    market = client.get(f"/api/v1/market/{instrument_id}/history")
    sources = client.get(f"/api/v1/companies/{instrument_id}/sources")
    assert market.status_code == 200 and market.json()["snapshots"]
    assert sources.status_code == 200 and sources.json() == []

    created = client.post(
        "/api/v1/research",
        json={
            "stock_symbol": instrument["symbol"],
            "benchmark": "NIFTY_50",
            "horizon_days": 30,
            "idempotency_key": f"full-workflow-{uuid4()}",
        },
    )
    assert created.status_code == 202
    run_id = created.json()["research_run_id"]
    status = client.get(f"/api/v1/research/{run_id}")
    report = client.get(f"/api/v1/research/{run_id}/report")
    debate = client.get(f"/api/v1/research/{run_id}/debate")
    citations = client.get(f"/api/v1/research/{run_id}/citations")
    evidence = client.get(f"/api/v1/research/{run_id}/evidence")
    assert status.status_code == 200 and status.json()["status"] == "completed"
    assert report.status_code == 200 and report.json()["forecast"] is not None
    assert report.json()["structured_research"]["market_snapshot"]
    assert report.json()["citation_receipts"]
    assert debate.status_code == 200 and {item["agent_role"] for item in debate.json()} == {"research", "bull", "bear", "skeptic", "bull_rebuttal", "bear_rebuttal", "judge"}
    assert citations.status_code == 200 and citations.json()
    assert evidence.status_code == 200 and evidence.json()

    forecast_id = report.json()["forecast"]["forecast_id"]
    history = client.get("/api/v1/forecasts")
    assert history.status_code == 200
    stored_forecast = next(item for item in history.json() if item["forecast_id"] == forecast_id)
    assert stored_forecast["original_locked"] is True

    portfolio = client.post("/api/v1/portfolios", json={"name": f"Workflow {uuid4()}", "starting_cash_inr": 100000})
    assert portfolio.status_code == 201
    portfolio_id = portfolio.json()["portfolio_id"]
    allowed = client.post(
        f"/api/v1/portfolios/{portfolio_id}/orders/preview",
        json={"instrument_id": instrument_id, "side": "buy", "quantity": 1},
    )
    rejected = client.post(
        f"/api/v1/portfolios/{portfolio_id}/orders/preview",
        json={"instrument_id": instrument_id, "side": "buy", "quantity": 100000},
    )
    assert allowed.status_code == 200 and allowed.json()["allowed"] is True
    assert rejected.status_code == 200 and rejected.json()["allowed"] is False
    order = client.post(
        f"/api/v1/portfolios/{portfolio_id}/orders",
        json={"instrument_id": instrument_id, "side": "buy", "quantity": 1},
    )
    assert order.status_code == 201
    assert client.get(f"/api/v1/portfolios/{portfolio_id}").status_code == 200

    for scenario in ("real_shock", "fake_shock", "poisoned_document"):
        shock = client.post("/api/v1/shock-tests", json={"scenario_type": scenario})
        assert shock.status_code == 201 and shock.json()["pass_status"] is True
        assert client.get(f"/api/v1/shock-tests/{shock.json()['test_id']}").status_code == 200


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
        for field_name, value in {
            "probability": 0.1,
            "benchmark": "SENSEX",
            "horizon_days": 7,
            "target_event": "mutated after publication",
            "resolves_at": datetime(2026, 3, 1, tzinfo=timezone.utc),
        }.items():
            forecast = db.get(Forecast, forecast_id)
            setattr(forecast, field_name, value)
            with pytest.raises(ValueError, match="Immutable forecast field"):
                db.commit()
            db.rollback()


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


def test_shock_failure_is_persisted_as_failed_instead_of_prepassed(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_pipeline(*_args, **_kwargs):
        raise RuntimeError("simulated pipeline failure")

    monkeypatch.setattr(main_module, "complete_shock", fail_pipeline)
    response = client.post("/api/shock-tests", json={"scenario_type": "fake_shock"})
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "failed"
    assert body["pass_status"] is False
    assert body["result"]["error_code"] == "SHOCK_EXECUTION_FAILED"
