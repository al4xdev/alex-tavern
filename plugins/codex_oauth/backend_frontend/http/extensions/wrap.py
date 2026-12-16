"""The ChatGPT OAuth owner control plane, mounted at `/plugins/codex-oauth` (router seam).

Every route is POST behind the core's Origin + `X-Tavern-Token` boundary; the loopback
callback is guarded separately by its one-time random state. Responses are
`Cache-Control: no-store` with stable local messages only: no provider body, token or
submitted value is echoed. Bodies are read here rather than by a validation model so a
malformed capability is never reflected.
"""

import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Protocol

from backend_logic.extensions.codex_oauth import PLUGIN_ID, managers
from backend_logic.extensions.codex_oauth.contracts import OAuthError
from backend_logic.extensions.codex_oauth.oauth.manager import OAuthManager
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from backend_logic.storage.files import JsonValue

from .contracts import PluginRouter

_FLOW_ID = re.compile(r"[A-Za-z0-9_-]{32,128}")
_REGISTRATION_ID = re.compile(r"[A-Za-z0-9_-]{16,128}")


class Run(Protocol):
    def __call__(self) -> tuple[PluginRouter, ...]: ...


def wrap(original_run: Run) -> Run:
    def run() -> tuple[PluginRouter, ...]:
        return (*original_run(), PluginRouter(PLUGIN_ID, build_router(managers.current)))

    return run


def _reply(value: dict[str, JsonValue], status: int = 200) -> JSONResponse:
    return JSONResponse(value, status_code=status, headers={"Cache-Control": "no-store"})


async def _optional(request: Request, key: str, pattern: re.Pattern[str]) -> str | None:
    """A body of `{}` or `{key: null | matching string}`, exactly."""
    raw = await request.body()
    try:
        body: JsonValue = json.loads(raw) if raw else {}
    except ValueError:
        body = None
    if not isinstance(body, dict) or set(body) - {key}:
        raise OAuthError("invalid_request", "Invalid OAuth request.", 422)
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise OAuthError("invalid_request", "Invalid OAuth request.", 422)
    return value


async def _flow_id(request: Request) -> str:
    flow_id = await _optional(request, "flow_id", _FLOW_ID)
    if flow_id is None:
        raise OAuthError("invalid_request", "Invalid OAuth request.", 422)
    return flow_id


async def _guarded(operation: Callable[[], Awaitable[dict[str, JsonValue]]]) -> JSONResponse:
    try:
        return _reply(await operation())
    except OAuthError as error:
        return _reply({"error": error.code, "detail": str(error)}, error.status)
    except OSError:
        return _reply(
            {"error": "storage_error", "detail": "ChatGPT credential storage failed."}, 500
        )


def build_router(manager: Callable[[], OAuthManager]) -> APIRouter:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        # Backend shutdown closes the loopback listener; the persisted grant stays.
        await managers.close()

    router = APIRouter(lifespan=lifespan)

    @router.post("/oauth/start")
    async def start(request: Request) -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            registration_id = await _optional(request, "registration_id", _REGISTRATION_ID)
            owner = manager()
            async with owner.client_factory() as client:
                return await owner.start(client, registration_id)

        return await _guarded(operation)

    @router.post("/oauth/status")
    async def status(request: Request) -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            return await manager().status(await _optional(request, "flow_id", _FLOW_ID))

        return await _guarded(operation)

    @router.post("/oauth/cancel")
    async def cancel(request: Request) -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            await manager().cancel(await _flow_id(request))
            return {"cancelled": True}

        return await _guarded(operation)

    @router.post("/oauth/disconnect")
    async def disconnect() -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            owner = manager()
            async with owner.client_factory() as client:
                return await owner.disconnect(client)

        return await _guarded(operation)

    @router.post("/oauth/models")
    async def models() -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            owner = manager()
            async with owner.client_factory() as client:
                catalog = await owner.authorized_models(client)
            return {"models": [model.public() for model in catalog]}

        return await _guarded(operation)

    return router
