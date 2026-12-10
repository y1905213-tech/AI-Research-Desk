from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import json
import logging
from typing import Any, Callable, Iterable, Protocol

import httpx
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .models import MarketSnapshot
from .providers import FixtureMarketDataProvider
from .settings import get_settings

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_symbol(symbol: str) -> str:
    value = symbol.strip().upper()
    if ":" in value:
        value = value.split(":", 1)[1]
    return value


def normalize_timestamp(value: datetime | date | str) -> datetime:
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, datetime.min.time())
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        # Provider responses without an offset are treated as UTC and are
        # retained with a limitation rather than silently shifted.
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class MarketDataError(Exception):
    code = "MARKET_DATA_ERROR"


class ProviderNotConfiguredError(MarketDataError):
    code = "MARKET_DATA_PROVIDER_NOT_CONFIGURED"


class ProviderUnavailableError(MarketDataError):
    code = "MARKET_DATA_PROVIDER_UNAVAILABLE"


class ProviderRateLimitError(MarketDataError):
    code = "MARKET_DATA_PROVIDER_RATE_LIMITED"


class DataNotFoundError(MarketDataError):
    code = "MARKET_DATA_NOT_FOUND"


class InvalidProviderResponseError(MarketDataError):
    code = "MARKET_DATA_INVALID_RESPONSE"


@dataclass(frozen=True)
class ProviderPricePoint:
    symbol: str
    price: float
    timestamp: datetime
    currency: str = "INR"
    data_type: str = "historical"
    provider_ref: str | None = None
    volume: int | None = None
    limitations: list[str] = field(default_factory=list)


class MarketDataProvider(Protocol):
    """Provider-neutral boundary used by the research orchestrator."""

    name: str
    mode: str

    def get_historical(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
    ) -> list[ProviderPricePoint]:
        ...

    def get_latest(self, symbol: str) -> ProviderPricePoint:
        ...


class FixtureMarketDataAdapter:
    """Adapter for deterministic local fixtures; never represents live data."""

    name = "fixture-market-provider"
    mode = "fixture"

    def __init__(self, provider: FixtureMarketDataProvider | None = None):
        self.provider = provider or FixtureMarketDataProvider()

    def _instrument_id(self, symbol: str) -> str:
        return f"nse:{normalize_symbol(symbol)}"

    def get_historical(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
    ) -> list[ProviderPricePoint]:
        del interval
        points: list[ProviderPricePoint] = []
        for raw in self.provider.get_prices(self._instrument_id(symbol), days=30):
            timestamp = normalize_timestamp(raw["observed_at"])
            if start and timestamp < normalize_timestamp(start):
                continue
            if end and timestamp >= normalize_timestamp(end):
                continue
            points.append(
                ProviderPricePoint(
                    symbol=normalize_symbol(symbol),
                    price=float(raw["close"]),
                    timestamp=timestamp,
                    currency="INR",
                    data_type="historical",
                    provider_ref=f"fixture:{self._instrument_id(symbol)}:{timestamp.date().isoformat()}",
                    volume=int(raw["volume"]) if raw.get("volume") is not None else None,
                    limitations=[
                        "Synthetic fixture data for local development and tests; not market data.",
                        "Do not use this snapshot for an investment decision.",
                    ],
                )
            )
        if not points:
            raise DataNotFoundError(f"No fixture observations were found for {symbol}.")
        return points

    def get_latest(self, symbol: str) -> ProviderPricePoint:
        raw = self.provider.get_quote(self._instrument_id(symbol))
        return ProviderPricePoint(
            symbol=normalize_symbol(symbol),
            price=float(raw["last_price"]),
            timestamp=normalize_timestamp(raw["observed_at"]),
            currency="INR",
            data_type="delayed",
            provider_ref=f"fixture:{self._instrument_id(symbol)}:latest",
            volume=int(raw["volume"]) if raw.get("volume") is not None else None,
            limitations=[
                "Synthetic fixture data for local development and tests; not a live quote.",
                "Freshness is not evidence that this is current exchange data.",
            ],
        )


class YFinanceProvider:
    """Historical prototype using yfinance.

    yfinance is a third-party source. It is intentionally labelled as a
    historical prototype and is never described as an official NSE feed.
    """

    name = "yfinance"
    mode = "historical"

    THIRD_PARTY_LIMITATION = "yfinance is a third-party historical-data source; it is not an official NSE feed."
    NO_EXECUTION_LIMITATION = "Historical bars are not trading-execution quotes."

    def __init__(
        self,
        timeout_seconds: int = 15,
        ticker_factory: Callable[[str], Any] | None = None,
    ):
        self.timeout_seconds = timeout_seconds
        if ticker_factory is None:
            try:
                import yfinance as yf
            except ImportError as exc:
                raise ProviderUnavailableError(
                    "The yfinance dependency is not installed. Install backend dependencies before selecting MARKET_DATA_PROVIDER=yfinance."
                ) from exc
            ticker_factory = yf.Ticker
        self._ticker_factory = ticker_factory

    @staticmethod
    def ticker_symbol(symbol: str) -> str:
        value = normalize_symbol(symbol)
        if value.endswith(".NS") or value.endswith(".BO"):
            return value
        return f"{value}.NS"

    def _history(self, ticker: Any, **kwargs: Any) -> Any:
        try:
            return ticker.history(timeout=self.timeout_seconds, auto_adjust=False, actions=False, **kwargs)
        except TypeError:
            # Some test doubles and older yfinance versions do not accept
            # timeout/actions; retrying with fewer options does not fabricate data.
            return ticker.history(auto_adjust=False, actions=False, **kwargs)

    @staticmethod
    def _value(row: Any, key: str) -> Any:
        value = row.get(key) if hasattr(row, "get") else None
        if hasattr(value, "iloc"):
            value = value.iloc[0]
        return value

    @staticmethod
    def _number(value: Any) -> float | None:
        try:
            result = float(value)
        except (TypeError, ValueError):
            return None
        return result if math.isfinite(result) else None

    @staticmethod
    def _timestamp(value: Any) -> datetime:
        if hasattr(value, "to_pydatetime"):
            value = value.to_pydatetime()
        return normalize_timestamp(value)

    def _from_frame(
        self,
        symbol: str,
        frame: Any,
        data_type: str,
    ) -> list[ProviderPricePoint]:
        if frame is None or getattr(frame, "empty", False):
            raise DataNotFoundError(f"yfinance returned no observations for {symbol}.")
        result: list[ProviderPricePoint] = []
        ticker = self.ticker_symbol(symbol)
        for index, row in frame.iterrows():
            close = self._number(self._value(row, "Close"))
            if close is None or close <= 0:
                continue
            volume_value = self._number(self._value(row, "Volume"))
            raw_timestamp = index.to_pydatetime() if hasattr(index, "to_pydatetime") else index
            timestamp_was_naive = getattr(raw_timestamp, "tzinfo", None) is None
            timestamp = self._timestamp(index)
            limitations = [
                self.THIRD_PARTY_LIMITATION,
                self.NO_EXECUTION_LIMITATION,
                "MarketSnapshot price uses the provider's unadjusted Close field.",
            ]
            if timestamp_was_naive:
                limitations.append("The provider returned a timestamp without an offset; it was interpreted as UTC.")
            result.append(
                ProviderPricePoint(
                    symbol=normalize_symbol(symbol),
                    price=close,
                    timestamp=timestamp,
                    currency="INR",
                    data_type=data_type,
                    provider_ref=f"{ticker}:{timestamp.isoformat()}",
                    volume=int(volume_value) if volume_value is not None else None,
                    limitations=limitations,
                )
            )
        if not result:
            raise DataNotFoundError(f"yfinance returned no valid prices for {symbol}.")
        return result

    def get_historical(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
    ) -> list[ProviderPricePoint]:
        ticker = self._ticker_factory(self.ticker_symbol(symbol))
        kwargs: dict[str, Any] = {"interval": interval}
        if start is not None:
            kwargs["start"] = normalize_timestamp(start)
        if end is not None:
            kwargs["end"] = normalize_timestamp(end)
        try:
            frame = self._history(ticker, **kwargs)
        except Exception as exc:
            raise self._map_error(exc, symbol) from exc
        return self._from_frame(symbol, frame, "historical")

    def get_latest(self, symbol: str) -> ProviderPricePoint:
        # This deliberately requests only the recent intraday window. If it is
        # empty, the service reports unavailable rather than falling back to an
        # old daily bar and calling it current.
        ticker = self._ticker_factory(self.ticker_symbol(symbol))
        try:
            frame = self._history(ticker, period="1d", interval="1m")
        except Exception as exc:
            raise self._map_error(exc, symbol) from exc
        return self._from_frame(symbol, frame, "delayed")[-1]

    @staticmethod
    def _map_error(exc: Exception, symbol: str) -> MarketDataError:
        message = str(exc).lower()
        if "429" in message or "rate limit" in message or "too many" in message:
            return ProviderRateLimitError(f"yfinance rate limit reached while loading {symbol}.")
        if isinstance(exc, DataNotFoundError):
            return exc
        return ProviderUnavailableError(f"yfinance could not load data for {symbol}.")


class UpstoxProvider:
    """Optional live quote adapter.

    It is disabled unless both an access token and an instrument-key mapping
    are configured. It only reads quotes; it never submits orders.
    """

    name = "upstox"
    mode = "live"

    def __init__(
        self,
        access_token: str | None = None,
        instrument_keys: dict[str, str] | None = None,
        base_url: str = "https://api.upstox.com",
        timeout_seconds: int = 15,
    ):
        self.access_token = access_token
        self.instrument_keys = {normalize_symbol(k): v for k, v in (instrument_keys or {}).items()}
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def _key(self, symbol: str) -> str:
        if not self.access_token:
            raise ProviderNotConfiguredError("Upstox is disabled because UPSTOX_ACCESS_TOKEN is not configured.")
        key = self.instrument_keys.get(normalize_symbol(symbol))
        if not key:
            raise ProviderNotConfiguredError(
                f"No Upstox instrument key is configured for {normalize_symbol(symbol)}; no quote was requested."
            )
        return key

    def get_historical(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
    ) -> list[ProviderPricePoint]:
        del start, end, interval
        raise ProviderNotConfiguredError(
            f"Upstox historical candles are not enabled in this adapter for {normalize_symbol(symbol)}."
        )

    def get_latest(self, symbol: str) -> ProviderPricePoint:
        instrument_key = self._key(symbol)
        url = f"{self.base_url}/v2/market-quote/quotes"
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                response = client.get(
                    url,
                    params={"instrument_key": instrument_key},
                    headers={
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {self.access_token}",
                    },
                )
        except httpx.TimeoutException as exc:
            raise ProviderUnavailableError("Upstox quote request timed out.") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError("Upstox quote request failed.") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("Upstox rate limit reached.")
        if response.status_code >= 500:
            raise ProviderUnavailableError(f"Upstox returned a server error ({response.status_code}).")
        if response.status_code >= 400:
            raise ProviderUnavailableError(f"Upstox rejected the quote request ({response.status_code}).")
        try:
            payload = response.json()
        except ValueError as exc:
            raise InvalidProviderResponseError("Upstox returned invalid JSON.") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        record = next(iter(data.values()), None) if isinstance(data, dict) else None
        if not isinstance(record, dict):
            raise InvalidProviderResponseError("Upstox returned no quote record.")
        price = YFinanceProvider._number(record.get("last_price"))
        raw_timestamp = record.get("timestamp") or record.get("last_trade_time")
        if price is None or price <= 0 or raw_timestamp is None:
            raise InvalidProviderResponseError("Upstox quote did not include a valid price and timestamp.")
        try:
            timestamp = normalize_timestamp(datetime.fromtimestamp(float(raw_timestamp) / 1000, tz=timezone.utc))
        except (TypeError, ValueError, OverflowError) as exc:
            raise InvalidProviderResponseError("Upstox quote timestamp was invalid.") from exc
        return ProviderPricePoint(
            symbol=normalize_symbol(symbol),
            price=price,
            timestamp=timestamp,
            currency="INR",
            data_type="live",
            provider_ref=f"{record.get('instrument_token') or instrument_key}:{timestamp.isoformat()}",
            volume=int(record["volume"]) if record.get("volume") is not None else None,
            limitations=[
                "Live quote supplied by the optional Upstox adapter.",
                "Provider access, exchange entitlements, rate limits, and terms must be verified before production use.",
            ],
        )


@dataclass(frozen=True)
class NormalizedMarketSnapshot:
    symbol: str
    price: float
    timestamp: datetime
    currency: str
    source_provider: str
    data_type: str
    freshness: str
    delay_seconds: int | None
    provider_ref: str | None
    volume: int | None
    limitations: list[str]


class MarketDataService:
    """Normalizes, validates, and persists provider snapshots."""

    def __init__(
        self,
        providers: dict[str, MarketDataProvider] | None = None,
        freshness_minutes: int | None = None,
    ):
        self._providers = providers or {}
        self.freshness_minutes = freshness_minutes or get_settings().market_data_freshness_minutes

    def provider(self, name: str | None = None) -> MarketDataProvider:
        selected = (name or get_settings().market_data_provider).strip().lower()
        if selected not in self._providers:
            settings = get_settings()
            if selected == "fixture":
                self._providers[selected] = FixtureMarketDataAdapter()
            elif selected == "yfinance":
                self._providers[selected] = YFinanceProvider(timeout_seconds=settings.yfinance_timeout_seconds)
            elif selected == "upstox":
                try:
                    mapping = json.loads(settings.upstox_instrument_keys_json or "{}")
                except json.JSONDecodeError as exc:
                    raise ProviderNotConfiguredError("UPSTOX_INSTRUMENT_KEYS_JSON is not valid JSON.") from exc
                self._providers[selected] = UpstoxProvider(
                    access_token=settings.upstox_access_token,
                    instrument_keys=mapping,
                    base_url=settings.upstox_base_url,
                    timeout_seconds=settings.request_timeout_seconds,
                )
            else:
                raise ProviderNotConfiguredError(f"Unknown market data provider: {selected}.")
        return self._providers[selected]

    def normalize(
        self,
        point: ProviderPricePoint,
        provider: MarketDataProvider,
        now: datetime | None = None,
    ) -> NormalizedMarketSnapshot:
        current = normalize_timestamp(now or utc_now())
        timestamp = normalize_timestamp(point.timestamp)
        try:
            price = float(point.price)
        except (TypeError, ValueError) as exc:
            raise InvalidProviderResponseError("Provider returned a non-numeric price.") from exc
        if not math.isfinite(price) or price <= 0:
            raise InvalidProviderResponseError("Provider returned a non-positive or non-finite price.")
        age = max(0, int((current - timestamp).total_seconds()))
        if point.data_type == "historical":
            freshness = "historical"
            delay_seconds: int | None = age
        elif getattr(provider, "mode", "") == "fixture":
            freshness = "delayed"
            delay_seconds = age
        elif age <= self.freshness_minutes * 60:
            freshness = "fresh"
            delay_seconds = age
        elif age <= self.freshness_minutes * 60 * 4:
            freshness = "delayed"
            delay_seconds = age
        else:
            freshness = "stale"
            delay_seconds = age
        return NormalizedMarketSnapshot(
            symbol=normalize_symbol(point.symbol),
            price=round(price, 8),
            timestamp=timestamp,
            currency=(point.currency or "INR").upper(),
            source_provider=getattr(provider, "name", "unknown-provider"),
            data_type=point.data_type,
            freshness=freshness,
            delay_seconds=delay_seconds,
            provider_ref=point.provider_ref,
            volume=point.volume,
            limitations=list(dict.fromkeys(point.limitations)),
        )

    def historical(
        self,
        symbol: str,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
        provider_name: str | None = None,
        now: datetime | None = None,
    ) -> list[NormalizedMarketSnapshot]:
        provider = self.provider(provider_name)
        try:
            points = provider.get_historical(symbol, start=start, end=end, interval=interval)
        except MarketDataError:
            raise
        except Exception as exc:
            raise ProviderUnavailableError(f"{provider.name} failed while loading historical data.") from exc
        return [self.normalize(point, provider, now=now) for point in points]

    def latest(
        self,
        symbol: str,
        provider_name: str | None = None,
        now: datetime | None = None,
    ) -> NormalizedMarketSnapshot:
        provider = self.provider(provider_name)
        try:
            point = provider.get_latest(symbol)
        except MarketDataError:
            raise
        except Exception as exc:
            raise ProviderUnavailableError(f"{provider.name} failed while loading the latest data.") from exc
        return self.normalize(point, provider, now=now)

    @staticmethod
    def store(db: Session, snapshot: NormalizedMarketSnapshot, instrument_id: str) -> MarketSnapshot:
        existing = db.scalar(
            select(MarketSnapshot).where(
                MarketSnapshot.instrument_id == instrument_id,
                MarketSnapshot.source_provider == snapshot.source_provider,
                MarketSnapshot.data_type == snapshot.data_type,
                or_(
                    MarketSnapshot.timestamp == snapshot.timestamp,
                    and_(
                        snapshot.source_provider.startswith("fixture"),
                        snapshot.provider_ref is not None,
                        MarketSnapshot.provider_ref == snapshot.provider_ref,
                    ),
                ),
            )
        )
        if existing is not None:
            return existing
        model = MarketSnapshot(
            instrument_id=instrument_id,
            symbol=snapshot.symbol,
            price=snapshot.price,
            timestamp=snapshot.timestamp,
            currency=snapshot.currency,
            source_provider=snapshot.source_provider,
            data_type=snapshot.data_type,
            freshness=snapshot.freshness,
            delay_seconds=snapshot.delay_seconds,
            volume=snapshot.volume,
            provider_ref=snapshot.provider_ref,
            limitations_json=snapshot.limitations,
        )
        db.add(model)
        return model

    def collect_historical(
        self,
        db: Session,
        symbol: str,
        instrument_id: str,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
        provider_name: str | None = None,
        now: datetime | None = None,
    ) -> list[MarketSnapshot]:
        snapshots = self.historical(symbol, start=start, end=end, interval=interval, provider_name=provider_name, now=now)
        models = [self.store(db, snapshot, instrument_id) for snapshot in snapshots]
        db.commit()
        return models

    def collect_latest(
        self,
        db: Session,
        symbol: str,
        instrument_id: str,
        provider_name: str | None = None,
        now: datetime | None = None,
    ) -> MarketSnapshot:
        snapshot = self.latest(symbol, provider_name=provider_name, now=now)
        model = self.store(db, snapshot, instrument_id)
        db.commit()
        return model

    @staticmethod
    def as_dict(snapshot: MarketSnapshot | NormalizedMarketSnapshot) -> dict[str, Any]:
        if isinstance(snapshot, MarketSnapshot):
            return {
                "snapshot_id": snapshot.id,
                "symbol": snapshot.symbol,
                "price": snapshot.price,
                "timestamp": snapshot.timestamp,
                "currency": snapshot.currency,
                "source_provider": snapshot.source_provider,
                "data_type": snapshot.data_type,
                "freshness": snapshot.freshness,
                "delay_seconds": snapshot.delay_seconds,
                "volume": snapshot.volume,
                "provider_ref": snapshot.provider_ref,
                "limitations": snapshot.limitations_json or [],
            }
        return {
            "symbol": snapshot.symbol,
            "price": snapshot.price,
            "timestamp": snapshot.timestamp,
            "currency": snapshot.currency,
            "source_provider": snapshot.source_provider,
            "data_type": snapshot.data_type,
            "freshness": snapshot.freshness,
            "delay_seconds": snapshot.delay_seconds,
            "volume": snapshot.volume,
            "provider_ref": snapshot.provider_ref,
            "limitations": snapshot.limitations,
        }


market_data_service = MarketDataService()

