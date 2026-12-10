from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MarketDataProvider(Protocol):
    name: str
    mode: str

    def search_instruments(self, query: str) -> list[dict[str, Any]]: ...
    def get_instrument(self, instrument_id: str) -> dict[str, Any] | None: ...
    def get_quote(self, instrument_id: str) -> dict[str, Any]: ...
    def get_prices(self, instrument_id: str, days: int = 30) -> list[dict[str, Any]]: ...


class LLMProvider(Protocol):
    name: str
    mode: str

    def complete(self, role: str, instrument: dict[str, Any], evidence_ids: list[str]) -> dict[str, Any]: ...


FIXTURE_INSTRUMENTS: list[dict[str, Any]] = [
    {
        "id": "nse:RELIANCE",
        "company_id": "fixture-company-reliance",
        "symbol": "RELIANCE",
        "name": "Reliance Industries Ltd. (fixture)",
        "exchange": "NSE",
        "sector": "Energy",
        "currency": "INR",
        "price": 2_940.0,
        "volume": 4_200_000,
    },
    {
        "id": "nse:INFY",
        "company_id": "fixture-company-infy",
        "symbol": "INFY",
        "name": "Infosys Ltd. (fixture)",
        "exchange": "NSE",
        "sector": "Information Technology",
        "currency": "INR",
        "price": 1_720.0,
        "volume": 2_900_000,
    },
    {
        "id": "nse:HDFCBANK",
        "company_id": "fixture-company-hdfc",
        "symbol": "HDFCBANK",
        "name": "HDFC Bank Ltd. (fixture)",
        "exchange": "NSE",
        "sector": "Financial Services",
        "currency": "INR",
        "price": 1_910.0,
        "volume": 3_500_000,
    },
]


class FixtureMarketDataProvider:
    name = "fixture-market-provider"
    mode = "fixture"

    def search_instruments(self, query: str) -> list[dict[str, Any]]:
        normalized = query.strip().lower()
        if not normalized:
            return []
        return [
            item
            for item in FIXTURE_INSTRUMENTS
            if normalized in item["symbol"].lower()
            or normalized in item["name"].lower()
            or normalized in item["sector"].lower()
        ]

    def get_instrument(self, instrument_id: str) -> dict[str, Any] | None:
        return next((item for item in FIXTURE_INSTRUMENTS if item["id"] == instrument_id), None)

    def get_quote(self, instrument_id: str) -> dict[str, Any]:
        item = self.get_instrument(instrument_id)
        if item is None:
            raise KeyError(instrument_id)
        now = utc_now()
        return {
            "instrument_id": instrument_id,
            "last_price": item["price"],
            "volume": item["volume"],
            "observed_at": now,
            "quality_status": "fixture",
            "provider": self.name,
        }

    def get_prices(self, instrument_id: str, days: int = 30) -> list[dict[str, Any]]:
        item = self.get_instrument(instrument_id)
        if item is None:
            raise KeyError(instrument_id)
        now = utc_now()
        points: list[dict[str, Any]] = []
        for index in range(days):
            observed_at = now - timedelta(days=days - index - 1)
            drift = ((index % 7) - 3) * item["price"] * 0.003
            close = round(item["price"] * (0.97 + index / (days * 130)) + drift, 2)
            points.append(
                {
                    "observed_at": observed_at,
                    "close": close,
                    "adjusted_close": close,
                    "volume": int(item["volume"] * (0.8 + (index % 5) * 0.07)),
                    "quality_status": "fixture",
                    "provider": self.name,
                }
            )
        return points


class FixtureEvidenceProvider:
    name = "fixture-evidence-provider"
    mode = "fixture"

    def documents_for(self, instrument: dict[str, Any]) -> list[dict[str, Any]]:
        now = utc_now()
        symbol = instrument["symbol"]
        records = [
            {
                "source_type": "filing",
                "publisher": "Fixture company filing source",
                "provider_ref": f"filing:{instrument['instrument_id']}:quarterly",
                "title": f"{symbol} quarterly filing (fixture)",
                "content": f"Fixture evidence for {symbol}: the company reported a stable operating trend in the illustrative period. This is synthetic test content, not a filing.",
                "locator": "page 1, operating summary",
            },
            {
                "source_type": "news",
                "publisher": "Fixture news source",
                "provider_ref": f"news:{instrument['instrument_id']}:sector",
                "title": f"{symbol} sector context (fixture)",
                "content": f"Fixture evidence for {symbol}: sector demand remains a monitored variable. This is synthetic test content, not a news report.",
                "locator": "paragraph 1",
            },
        ]
        result = []
        for index, record in enumerate(records):
            content_hash = hashlib.sha256(record["content"].encode()).hexdigest()
            passage_hash = hashlib.sha256(record["content"].encode()).hexdigest()
            result.append(
                {
                    "id": f"fixture-doc-{instrument['symbol'].lower()}-{index}",
                    "source_type": record["source_type"],
                    "publisher": record["publisher"],
                    "provider_name": self.name,
                    "provider_ref": record["provider_ref"],
                    "title": record["title"],
                    "published_at": now - timedelta(days=index + 1),
                    "retrieved_at": now,
                    "content_hash": f"sha256:{content_hash}",
                    "url": None,
                    "trust_status": "fixture",
                    "content_text": record["content"],
                    "passage": {
                        "id": f"fixture-passage-{instrument['symbol'].lower()}-{index}",
                        "locator": record["locator"],
                        "text": record["content"],
                        "text_hash": f"sha256:{passage_hash}",
                    },
                }
            )
        return result


class FixtureLLMProvider:
    name = "fixture-agent-provider"
    mode = "fixture"

    def complete(self, role: str, instrument: dict[str, Any], evidence_ids: list[str]) -> dict[str, Any]:
        theses = {
            "fundamentals": "The illustrative operating trend is constructive, but the evidence packet is too small for a strong fundamental conclusion.",
            "market_quant": "The illustrative price path is mildly positive relative to its recent range, with no claim of a persistent trend.",
            "news_integrity": "The packet contains only synthetic sources; external corroboration is required before treating the narrative as factual market news.",
        }
        return {
            "role": role,
            "stance": "cautious-positive" if role != "news_integrity" else "needs-corroboration",
            "thesis": theses[role],
            "confidence": 0.55 if role != "news_integrity" else 0.35,
            "evidence_ids": evidence_ids,
            "objection": "Fixture evidence is deliberately limited and must not be presented as live market research.",
            "model": self.name,
        }
