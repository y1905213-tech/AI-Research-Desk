from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.market_data import (
    DataNotFoundError,
    MarketDataService,
    ProviderPricePoint,
    YFinanceProvider,
)
from app.models import MarketSnapshot


class SyntheticProvider:
    name = "recorded-fixture-provider"
    mode = "fixture"

    def __init__(self, timestamp: datetime | None = None):
        self.timestamp = timestamp or datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)

    def get_historical(self, symbol, start=None, end=None, interval="1d"):
        del start, end, interval
        return [
            ProviderPricePoint(
                symbol=symbol,
                price=123.456789,
                timestamp=self.timestamp.replace(tzinfo=None),
                data_type="historical",
                limitations=["Recorded synthetic fixture; not live data."],
            )
        ]

    def get_latest(self, symbol):
        return ProviderPricePoint(
            symbol=symbol,
            price=123.456789,
            timestamp=self.timestamp,
            data_type="live",
            limitations=["Recorded synthetic fixture; not live data."],
        )


def test_normalization_uses_utc_and_explicit_historical_freshness() -> None:
    provider = SyntheticProvider()
    service = MarketDataService({"recorded": provider}, freshness_minutes=15)

    snapshot = service.historical(
        "NSE:RELIANCE",
        provider_name="recorded",
        now=datetime(2026, 1, 3, tzinfo=timezone.utc),
    )[0]

    assert snapshot.symbol == "RELIANCE"
    assert snapshot.price == 123.456789
    assert snapshot.timestamp.tzinfo == timezone.utc
    assert snapshot.freshness == "historical"
    assert snapshot.data_type == "historical"
    assert snapshot.source_provider == "recorded-fixture-provider"
    assert "Recorded synthetic fixture" in snapshot.limitations[0]


def test_latest_data_is_marked_stale_when_provider_timestamp_is_old() -> None:
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    provider = SyntheticProvider(old)
    provider.mode = "live"
    service = MarketDataService({"recorded": provider}, freshness_minutes=15)

    snapshot = service.latest(
        "INFY",
        provider_name="recorded",
        now=old + timedelta(seconds=(15 * 60 * 4) + 1),
    )

    assert snapshot.freshness == "stale"
    assert snapshot.delay_seconds == (15 * 60 * 4) + 1


def test_provider_failure_does_not_fall_back_to_old_snapshot() -> None:
    class UnavailableProvider(SyntheticProvider):
        name = "unavailable-recorded-provider"

        def get_latest(self, symbol):
            raise DataNotFoundError(f"No current observation for {symbol}")

    service = MarketDataService({"unavailable": UnavailableProvider()})

    with pytest.raises(DataNotFoundError):
        service.latest("HDFCBANK", provider_name="unavailable")


def test_yfinance_adapter_is_historical_and_never_claims_official_nse_feed() -> None:
    index = pd.DatetimeIndex([pd.Timestamp("2026-01-02", tz="Asia/Kolkata")])
    frame = pd.DataFrame(
        {"Close": [100.0], "Adj Close": [99.5], "Volume": [1000]},
        index=index,
    )
    requested = []

    class FakeTicker:
        def history(self, **kwargs):
            requested.append(kwargs)
            return frame

    provider = YFinanceProvider(ticker_factory=lambda ticker: (requested.append(ticker), FakeTicker())[1])
    points = provider.get_historical("RELIANCE")

    assert requested[0] == "RELIANCE.NS"
    assert points[0].data_type == "historical"
    assert provider.THIRD_PARTY_LIMITATION in points[0].limitations
    assert "not an official NSE feed" in provider.THIRD_PARTY_LIMITATION
    assert points[0].price == 100.0


def test_market_routes_persist_normalized_snapshots_and_expose_limitations() -> None:
    from app.main import app

    with TestClient(app) as client:
        history = client.get("/api/v1/market/RELIANCE/history", params={"provider": "fixture"})
        assert history.status_code == 200
        body = history.json()
        assert body["source_provider"] == "fixture-market-provider"
        assert body["data_quality"] == "historical"
        assert body["snapshots"]
        assert body["snapshots"][0]["currency"] == "INR"
        assert body["snapshots"][0]["freshness"] == "historical"
        assert body["snapshots"][0]["limitations"]

        latest = client.get("/api/market/RELIANCE/latest", params={"provider": "fixture"})
        assert latest.status_code == 200
        assert latest.json()["snapshots"][0]["freshness"] == "delayed"

    with SessionLocal() as db:
        stored = db.scalars(select(MarketSnapshot).where(MarketSnapshot.symbol == "RELIANCE", MarketSnapshot.source_provider == "fixture-market-provider")).all()
        assert stored
        assert all(row.source_provider == "fixture-market-provider" for row in stored)

