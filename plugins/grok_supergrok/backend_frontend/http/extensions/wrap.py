"""The SuperGrok owner control plane, mounted at `/plugins/grok-supergrok` (router seam).

Every route is POST, status reads included: the core's Origin + `X-Tavern-Token` boundary
then also protects the transient user code. Responses are `Cache-Control: no-store` and carry
only stable local messages: no provider body, token or submitted value is echoed. Bodies are
read here rather than by a validation model so a malformed capability is never reflected.
`/oauth/refresh`, `/oauth/billing` and `/oauth/catalog-check` are explicit owner diagnostics,
never automatic probes.
"""

import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Protocol

from backend_logic.extensions.grok_supergrok import PLUGIN_ID, managers
from backend_logic.extensions.grok_supergrok.contracts import OAuthError
from backend_logic.extensions.grok_supergrok.oauth.manager import OAuthManager
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from backend_logic.storage.files import JsonValue

from .contracts import PluginRouter

_FLOW_ID = re.compile(r"[A-Za-z0-9_-]{32,128}")


class Run(Protocol):
    def __call__(self) -> tuple[PluginRouter, ...]: ...


def wrap(original_run: Run) -> Run:
    def run() -> tuple[PluginRouter, ...]:
        return (*original_run(), PluginRouter(PLUGIN_ID, build_router(managers.current)))

    return run


def _reply(value: dict[str, JsonValue], status: int = 200) -> JSONResponse:
    return JSONResponse(value, status_code=status, headers={"Cache-Control": "no-store"})


async def _flow_id(request: Request) -> str:
    """The `{"flow_id": ...}` body, exactly; anything else is an invalid request."""
    try:
        body: JsonValue = json.loads(await request.body())
    except ValueError:
        body = None
    flow_id = body.get("flow_id") if isinstance(body, dict) and len(body) == 1 else None
    if not isinstance(flow_id, str) or _FLOW_ID.fullmatch(flow_id) is None:
        raise OAuthError("invalid_request", "Invalid OAuth request.", 422)
    return flow_id


async def _guarded(operation: Callable[[], Awaitable[dict[str, JsonValue]]]) -> JSONResponse:
    try:
        return _reply(await operation())
    except OAuthError as error:
        return _reply({"error": error.code, "detail": str(error)}, error.status)
    except OSError:
        return _reply(
            {"error": "storage_error", "detail": "SuperGrok credential storage failed."}, 500
        )


def build_router(manager: Callable[[], OAuthManager]) -> APIRouter:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        # Backend shutdown stops ephemeral authorization; the persisted grant stays.
        await managers.close()

    router = APIRouter(lifespan=lifespan)

    @router.post("/oauth/start")
    async def start() -> JSONResponse:
        return await _guarded(lambda: manager().start())

    @router.post("/oauth/flow")
    async def flow(request: Request) -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            return await manager().flow_status(await _flow_id(request))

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
            await manager().disconnect()
            return {"connected": False}

        return await _guarded(operation)

    @router.post("/oauth/status")
    async def status() -> JSONResponse:
        return await _guarded(lambda: manager().connection_status())

    @router.post("/oauth/refresh")
    async def refresh() -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            owner = manager()
            async with owner.client_factory() as client:
                return await owner.refresh(client)

        return await _guarded(operation)

    @router.post("/oauth/billing")
    async def billing() -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            owner = manager()
            async with owner.client_factory() as client:
                return await owner.billing(client)

        return await _guarded(operation)

    @router.post("/oauth/catalog-check")
    async def catalog_check() -> JSONResponse:
        """Current unexpired token only: no proactive refresh and no 401 recovery."""

        async def operation() -> dict[str, JsonValue]:
            owner = manager()
            async with owner.client_factory() as client:
                _, models = await owner.authorized_models(client, recover=False, refresh=False)
            return {"models": [model.public() for model in models]}

        return await _guarded(operation)

    @router.post("/oauth/models")
    async def models() -> JSONResponse:
        async def operation() -> dict[str, JsonValue]:
            owner = manager()
            async with owner.client_factory() as client:
                _, catalog = await owner.authorized_models(client)
            return {"models": [model.public() for model in catalog]}

        return await _guarded(operation)

    return router
