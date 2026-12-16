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
from backend_logic.plugins.boot.contracts import BootReport, unbooted
from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.environment.uv import UvWheelInstaller
from backend_logic.plugins.experiences.installer import CatalogInstaller
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.runtime.application.contracts import Input as AppInput
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.application.run import run as run_application
from backend_logic.runtime.bootstrap.experience.contracts import Failure
from backend_logic.runtime.build.contracts import UNKNOWN_BUILD, BuildInfo, BuildInput
from backend_logic.runtime.build.run import run as read_build
from backend_logic.runtime.paths import RuntimePaths

from .app import create_app
from .contracts import AppDependencies, PluginPlatform, RestartRequester
from .supervisor import RESTART_EXIT_CODE

# The repository root: `backend_logic/` and `backend_frontend/` live here, and so does the
# bundled plugin catalog (`plugins/`).
_REPOSITORY = Path(__file__).resolve().parent.parent.parent


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso_clock() -> str:
    return datetime.now(UTC).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


class ServerRestart:
    """The production RestartRequester: stop serving, then exit with the restart code.

    Under the supervisor the process is relaunched and boots the persisted active set; served
    without it (`python -m backend_frontend.http.server`), the process just exits.
    """

    def __init__(self) -> None:
        self.requested = False
        self._server: uvicorn.Server | None = None

    def attach(self, server: uvicorn.Server) -> None:
        self._server = server

    def request_restart(self) -> None:
        self.requested = True
        if self._server is not None:
            self._server.should_exit = True


class _IgnoredRestart:
    """For applications nobody serves through `main` (tests, embedding): nothing to exit."""

    def request_restart(self) -> None:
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
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
    build: BuildInfo = UNKNOWN_BUILD,
    boot: BootReport | None = None,
    spaces: SpaceHost | None = None,
    catalog_root: Path | None = None,
    environment: WheelInstaller | None = None,
    restart: RestartRequester | None = None,
) -> AsyncIterator[FastAPI]:
    """Open the runtime and its HTTP application for one lifetime.

    Plugin platform: `boot` is the boot child's report (an unbooted report otherwise);
    `spaces` the plugin spaces host (the boot child's process-wide one, else a host local to
    this application); `catalog_root` the bundled catalog (the repository's `plugins/`);
    `environment` installs plugin wheels (uv, which reaches the package index: tests pass a
    fake); `restart` exits for the supervisor (ignored by default).
    """
    resolved_data = _resolve_root(data_root or Path(os.environ.get("ROLEPLAY_DATA_DIR", ".data")))
    resolved_assets = _resolve_root(assets_root or (_REPOSITORY / "backend_logic" / "assets"))
    resolved_static = (
        static_dir
        if static_dir is not None
        else (Path(__file__).resolve().parent.parent / "static")
    )
    resolved_data.mkdir(parents=True, exist_ok=True)
    platform = PluginPlatform(
        boot=boot if boot is not None else unbooted(_REPOSITORY),
        data_root=resolved_data,
        catalog_root=_resolve_root(catalog_root or (_REPOSITORY / "plugins")),
        spaces=spaces if spaces is not None else SpaceHost(SpaceSetup(data_root=resolved_data)),
        environment=environment if environment is not None else UvWheelInstaller(),
        restart=restart if restart is not None else _IgnoredRestart(),
    )

    runtime_cm = run_application(
        AppInput(paths=RuntimePaths(data_root=resolved_data, assets_root=resolved_assets)),
        # First start activates the default Experience of the bundled catalog; like every
        # activation it takes effect at the next boot.
        installer=CatalogInstaller(
            data_root=platform.data_root,
            catalog_root=platform.catalog_root,
            spaces=platform.spaces,
            environment=platform.environment,
        ),
        reporter=_NoopReporter(),
        now=_utc_now,
        # Persisted per-session journal (sessions/{id}/debug.jsonl), see journal/README.md.
        evidence=JournalFactory(recorded_at=_iso_clock),
        client_factory=client_factory,
    )
    async with runtime_cm as runtime:
        runtime_state: RuntimeState = runtime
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
            access_token=secrets.token_urlsafe(32),
            static_dir=resolved_static,
            build=build,
            plugins=platform,
        )
        yield create_app(deps)


def build_app(
    *,
    data_root: Path | None = None,
    assets_root: Path | None = None,
    static_dir: Path | None = None,
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
    build: BuildInfo = UNKNOWN_BUILD,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(outer: FastAPI) -> AsyncIterator[None]:
        async with open_app(
            data_root=data_root,
            assets_root=assets_root,
            static_dir=static_dir,
            client_factory=client_factory,
            build=build,
        ) as inner:
            outer.mount("/", inner)
            yield

    return FastAPI(title="Alex Tavern", version=build.commit, lifespan=lifespan)


async def _serve(
    host: str,
    port: int,
    *,
    data_root: Path | None,
    boot: BootReport | None,
    spaces: SpaceHost | None,
) -> bool:
    """Serve until stopped; True when a restart was requested."""
    restart = ServerRestart()
    # The checkout root; a packaged build (no .git) is identified by the CI-stamped version.txt.
    root = Path(__file__).resolve().parents[2]
    build = read_build(
        BuildInput(
            repo_root=root,
            stamp_dirs=(root, root / "backend_frontend"),
            debug_env=os.environ.get("DEBUG", ""),
        )
    )
    async with open_app(
        data_root=data_root, boot=boot, spaces=spaces, restart=restart, build=build
    ) as app:
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
        restart.attach(server)
        await server.serve()
    return restart.requested


def main(
    *,
    data_root: Path | None = None,
    boot: BootReport | None = None,
    spaces: SpaceHost | None = None,
) -> int:
    """Serve the application; the exit status is the supervisor's restart code on request.

    The boot child passes its data root, boot report and plugin spaces explicitly; the
    direct entry resolves the data root from `ROLEPLAY_DATA_DIR` and serves unbooted.
    """
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    if data_root is None:
        raw_data_dir = os.environ.get("ROLEPLAY_DATA_DIR")
        data_root = Path(raw_data_dir) if raw_data_dir else None
    try:
        restarted = asyncio.run(_serve(host, port, data_root=data_root, boot=boot, spaces=spaces))
    except KeyboardInterrupt:
        # uvicorn already shut down gracefully on the signal; only the traceback is noise.
        return 0
    return RESTART_EXIT_CODE if restarted else 0


if __name__ == "__main__":
    raise SystemExit(main())
