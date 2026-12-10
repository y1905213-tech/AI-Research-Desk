from __future__ import annotations

from secrets import compare_digest

from fastapi import HTTPException, Request

from .settings import get_settings


def get_current_user(request: Request) -> str:
    """Resolve the authenticated owner for an API request.

    Local fixture mode intentionally remains usable without credentials. When
    AUTH_ENABLED=true, callers must provide an API key configured through
    API_KEYS_JSON. Values are compared in constant time and never logged.
    """

    settings = get_settings()
    if not settings.auth_enabled:
        return "local-user"
    presented = request.headers.get("X-API-Key", "")
    if not presented:
        raise HTTPException(status_code=401, detail={"code": "AUTHENTICATION_REQUIRED", "message": "Provide a valid X-API-Key."})
    for user_id, expected in settings.configured_api_keys.items():
        if compare_digest(presented, expected):
            return user_id
    raise HTTPException(status_code=401, detail={"code": "INVALID_API_KEY", "message": "The supplied API key is invalid."})
