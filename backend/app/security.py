from __future__ import annotations

from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from .settings import get_settings


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        return response


def client_ip(request: Request) -> str:
    """Use the peer address unless an explicit trusted-proxy list is configured."""

    peer = request.client.host if request.client else "unknown"
    trusted = {item.strip() for item in get_settings().trusted_proxy_ips.split(",") if item.strip()}
    if peer not in trusted:
        return peer
    forwarded = request.headers.get("X-Forwarded-For", "")
    if not forwarded:
        return peer
    return forwarded.split(",")[0].strip() or peer


def redact_log_value(key: str, value: str) -> str:
    lowered = key.lower()
    if any(token in lowered for token in ("authorization", "api-key", "token", "secret", "password", "cookie")):
        return "[redacted]"
    if len(value) > 240:
        return value[:80] + "…[truncated]"
    return value
