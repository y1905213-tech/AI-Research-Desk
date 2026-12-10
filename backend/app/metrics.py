from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from threading import Lock
from typing import Any


class InProcessMetrics:
    def __init__(self) -> None:
        self._lock = Lock()
        self.counters: dict[str, int] = defaultdict(int)
        self.latency_ms: dict[str, list[float]] = defaultdict(list)

    def inc(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self.counters[name] += amount

    def observe_latency(self, name: str, value_ms: float) -> None:
        with self._lock:
            bucket = self.latency_ms[name]
            bucket.append(value_ms)
            if len(bucket) > 500:
                del bucket[: len(bucket) - 500]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            latency = {}
            for name, values in self.latency_ms.items():
                if not values:
                    continue
                ordered = sorted(values)
                latency[name] = {
                    "count": len(ordered),
                    "p50_ms": ordered[len(ordered) // 2],
                    "p95_ms": ordered[int(len(ordered) * 0.95) - 1 if len(ordered) > 1 else 0],
                    "max_ms": ordered[-1],
                }
            return {
                "counters": dict(self.counters),
                "latency": latency,
                "generated_at": datetime.now(timezone.utc).isoformat(),
            }


metrics = InProcessMetrics()
