from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal, verify_database_connection
from app.main import app, settings
from app.models import Company, Instrument, ResearchRun
from app.services import ResearchOrchestrator, market_provider


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_database_connection_and_health(client: TestClient) -> None:
    verify_database_connection()
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["database"] == "connected"


def test_liveness_and_readiness_probes(client: TestClient) -> None:
    live = client.get("/api/v1/health/live")
    ready = client.get("/api/v1/health/ready")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"
    assert ready.status_code == 200
    assert ready.json()["database"] == "ready"


def test_operational_metrics_and_security_headers(client: TestClient) -> None:
    response = client.get("/api/v1/metrics")
    assert response.status_code == 200
    assert response.json()["scope"] == "process"
    assert "http.requests" in response.json()["metrics"]["counters"]
    assert response.headers["X-Request-ID"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_company_search_and_invalid_symbol(client: TestClient) -> None:
    response = client.get("/api/companies", params={"q": "reliance"})
    assert response.status_code == 200
    assert response.json()["items"][0]["symbol"] == "RELIANCE"

    invalid = client.post("/api/research", json={"stock_symbol": "NOT_A_REAL_SYMBOL", "benchmark": "NIFTY_50", "horizon_days": 90})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "INVALID_SYMBOL"


def test_invalid_horizon_is_rejected_by_request_validation(client: TestClient) -> None:
    response = client.post("/api/research", json={"stock_symbol": "RELIANCE", "benchmark": "NIFTY_50", "horizon_days": 0})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_ERROR"


def test_fixture_research_is_blocked_when_fixture_mode_is_disabled(client: TestClient) -> None:
    old_fixture_mode = settings.fixture_mode
    settings.fixture_mode = False
    try:
        response = client.post("/api/v1/research", json={"stock_symbol": "RELIANCE", "benchmark": "NIFTY_50", "horizon_days": 30, "mode": "fixture"})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "FIXTURE_MODE_DISABLED"
    finally:
        settings.fixture_mode = old_fixture_mode


def test_model_validation_errors_return_json_serializable_details(client: TestClient) -> None:
    response = client.post("/api/research", json={"question": "missing stock symbol"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "REQUEST_VALIDATION_ERROR"
    assert error["details"][0]["ctx"]["error"] == "stock_symbol is required"


def test_research_creation_status_debate_and_citations(client: TestClient) -> None:
    created = client.post("/api/research", json={"stock_symbol": "RELIANCE", "benchmark": "NIFTY_50", "horizon_days": 90, "research_config": {"language": "simple"}, "idempotency_key": "research-test-1"})
    assert created.status_code == 202
    run_id = created.json()["research_run_id"]
    assert created.json()["status"] in {"queued", "completed"}

    status = client.get(f"/api/research/{run_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "completed"
    assert status.json()["report_available"] is True

    debate = client.get(f"/api/research/{run_id}/debate")
    assert debate.status_code == 200
    assert {message["agent_role"] for message in debate.json()} == {"research", "bull", "bear", "skeptic", "bull_rebuttal", "bear_rebuttal", "judge"}
    assert all(message["content"].get("citation_receipts") is not None for message in debate.json())

    citations = client.get(f"/api/research/{run_id}/citations")
    assert citations.status_code == 200
    assert citations.json()[0]["passage"]["text"]
    assert citations.json()[0]["support_status"] == "fixture_only"

    report = client.get(f"/api/research/{run_id}/report")
    assert report.status_code == 200
    forecast = report.json()["forecast"]
    assert forecast is not None
    assert forecast["source_mode"] == "fixture-engine"
    assert 0 <= forecast["probability"] <= 1
    assert forecast["original_locked"] is True
    assert forecast["probability"] == forecast["original_probability"]
    assert forecast["benchmark"]["benchmark"] == forecast["original_benchmark"]
    assert "synthetic" in " ".join(report.json()["limitations"])

    listed_forecasts = client.get("/api/forecasts")
    assert listed_forecasts.status_code == 200
    assert any(item["forecast_id"] == forecast["forecast_id"] for item in listed_forecasts.json())


def test_duplicate_research_request_is_idempotent(client: TestClient) -> None:
    payload = {"stock_symbol": "INFY", "benchmark": "NIFTY_50", "horizon_days": 30, "idempotency_key": "duplicate-research-key"}
    first = client.post("/api/research", json=payload)
    second = client.post("/api/research", json=payload)
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["research_run_id"] == second.json()["research_run_id"]


def test_failed_research_run_is_recorded_safely(client: TestClient) -> None:
    with SessionLocal() as db:
        company = db.scalar(select(Company).where(Company.symbol == "INFY"))
        instrument = db.scalar(select(Instrument).where(Instrument.symbol == "INFY"))
        assert company is not None and instrument is not None
        run = ResearchRun(company_id=company.id, instrument_id=instrument.id, benchmark="NIFTY_50", horizon_days=30, mode="fixture", status_message="test")
        db.add(run)
        db.commit()
        db.refresh(run)
        run_id = run.id

    class FailingLLM:
        name = "failing-test-provider"
        mode = "test"

        def complete(self, role, instrument, evidence_ids):
            raise RuntimeError("intentional test failure")

    ResearchOrchestrator(session_factory=SessionLocal, market=market_provider, llm=FailingLLM()).run(run_id)
    with SessionLocal() as db:
        failed = db.get(ResearchRun, run_id)
        assert failed is not None
        assert failed.status == "failed"
        assert failed.failure_code == "RESEARCH_WORKFLOW_FAILED"
        assert failed.retry_count >= 1
