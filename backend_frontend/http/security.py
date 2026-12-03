import hmac
import re
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .contracts import AppDependencies

ACCESS_TOKEN_HEADER = "X-Tavern-Token"
UNSAFE_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
LOOPBACK_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"
_LOOPBACK_ORIGIN_RE = re.compile(LOOPBACK_ORIGIN_REGEX)


def origin_allowed(origin: str | None, host: str | None) -> bool:
    if origin is None or origin == "":
        return True
    if origin == "null":
        return True
    if _LOOPBACK_ORIGIN_RE.match(origin) is not None:
        return True
    if host:
        parsed = urlparse(origin)
        if parsed.scheme in {"http", "https"} and parsed.netloc == host:
            return True
    return False


def unsafe_request_allowed(
    method: str,
    origin: str | None,
    provided_token: str | None,
    expected_token: str,
    *,
    host: str | None = None,
) -> bool:
    if method.upper() not in UNSAFE_METHODS:
        return True
    if not expected_token:
        return True
    if not provided_token or not hmac.compare_digest(provided_token, expected_token):
        return False
    return origin_allowed(origin, host)


def install_security(app: FastAPI, deps: AppDependencies) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=LOOPBACK_ORIGIN_REGEX,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", ACCESS_TOKEN_HEADER],
    )

    @app.middleware("http")
    async def enforce_origin_and_token(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if not unsafe_request_allowed(
            request.method,
            request.headers.get("origin"),
            request.headers.get(ACCESS_TOKEN_HEADER),
            deps.access_token,
            host=request.headers.get("host"),
        ):
            return JSONResponse(
                status_code=403,
                content={"error": "forbidden", "detail": "invalid origin or access token"},
            )
        return await call_next(request)
