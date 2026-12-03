from __future__ import annotations

import asyncio
import os
import secrets
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI

from backend_logic.llm.evidence.journal.event.observer import JournalEvents
from backend_logic.llm.evidence.journal.sink import JournalFactory
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.runtime.contracts import InstalledPlugin
from backend_logic.plugins.runtime.factory import PluginHostFactory
from backend_logic.runtime.application.contracts import Input as AppInput
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.application.run import run as run_application
from backend_logic.runtime.bootstrap.experience.contracts import ExperienceId, Failure
from backend_logic.runtime.paths import RuntimePaths

from .app import create_app
from .contracts import AppDependencies


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso_clock() -> str:
    return datetime.now(UTC).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


class _NoopInstaller:
    def sync_hub(self, *, force: bool) -> None:
        del force

    def activate(self, experience_id: ExperienceId) -> None:
        del experience_id

    def rebuild_environment(self) -> None:
        return None


class _NoopReporter:
    def deferred(self, failure: Failure, *, cause: Exception) -> None:
        del failure, cause


def _resolve_root(path: Path) -> Path:
    return Path(os.path.abspath(path))


@asynccontextmanager
async def open_app(
    *,
    data_root: Path | None = None,
    assets_root: Path | None = None,
    static_dir: Path | None = None,
    installed_plugins: tuple[InstalledPlugin, ...] = (),
    experience_order: tuple[PluginId, ...] = (),
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
    version: str = "2.0.0-dev",
) -> AsyncIterator[FastAPI]:
    resolved_data = _resolve_root(data_root or Path(os.environ.get("ROLEPLAY_DATA_DIR", ".data")))
    resolved_assets = _resolve_root(
        assets_root or (Path(__file__).resolve().parent.parent.parent / "backend_logic" / "assets")
    )
    resolved_static = (
        static_dir
        if static_dir is not None
        else (Path(__file__).resolve().parent.parent / "static")
    )
    resolved_data.mkdir(parents=True, exist_ok=True)

    plugin_factory = PluginHostFactory(
        clock=_iso_clock,
        installed_plugins=installed_plugins,
        experience_order=experience_order,
    )
    runtime_cm = run_application(
        AppInput(paths=RuntimePaths(data_root=resolved_data, assets_root=resolved_assets)),
        plugins=plugin_factory,
        installer=_NoopInstaller(),
        reporter=_NoopReporter(),
        now=_utc_now,
        # Persisted per-session journal (sessions/{id}/debug.jsonl), see journal/README.md.
        evidence=JournalFactory(recorded_at=_iso_clock),
        client_factory=client_factory,
    )
    async with runtime_cm as runtime:
        runtime_state: RuntimeState = runtime
        if (
            plugin_factory.host is None
            or plugin_factory.turn_hooks is None
            or plugin_factory.input_filter is None
            or plugin_factory.output_filter is None
        ):
            raise RuntimeError("Plugin host was not constructed during application startup")
        # One journal binding for every synchronous event port of this runtime.
        events = JournalEvents(
            store=runtime_state.store, locks=runtime_state.locks, recorded_at=_iso_clock
        )
        deps = AppDependencies(
            runtime=runtime_state,
            events=events,
            # Only the compaction status port can be bound per runtime; the call-style
            # sinks (whisper guard, speech drop, roteiro) carry no session/turn routing.
            turn_sinks=events.as_turn_sinks(),
            clock=_iso_clock,
            new_operation_id=_new_id,
            new_session_id=_new_id,
            output_filter=plugin_factory.output_filter,
            input_filter=plugin_factory.input_filter,
            turn_hooks=plugin_factory.turn_hooks,
            plugin_host=plugin_factory.host,
            access_token=secrets.token_urlsafe(32),
            static_dir=resolved_static,
            version=version,
        )
        yield create_app(deps)


def build_app(
    *,
    data_root: Path | None = None,
    assets_root: Path | None = None,
    static_dir: Path | None = None,
    installed_plugins: tuple[InstalledPlugin, ...] = (),
    experience_order: tuple[PluginId, ...] = (),
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
    version: str = "2.0.0-dev",
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(outer: FastAPI) -> AsyncIterator[None]:
        async with open_app(
            data_root=data_root,
            assets_root=assets_root,
            static_dir=static_dir,
            installed_plugins=installed_plugins,
            experience_order=experience_order,
            client_factory=client_factory,
            version=version,
        ) as inner:
            outer.mount("/", inner)
            yield

    return FastAPI(title="Alex Tavern", version=version, lifespan=lifespan)


async def _serve(host: str, port: int, data_root: Path | None) -> None:
    async with open_app(data_root=data_root) as app:
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
        await server.serve()


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    raw_data_dir = os.environ.get("ROLEPLAY_DATA_DIR")
    data_root = Path(raw_data_dir) if raw_data_dir else None
    asyncio.run(_serve(host, port, data_root))


if __name__ == "__main__":
    main()
