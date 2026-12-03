from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime

import httpx

from ..bootstrap.experience.contracts import Installer, Reporter
from .contracts import EvidenceFactory, Input, PluginFactory, RuntimeState
from .pipeline import Pipe


@asynccontextmanager
async def run(
    initial: Input,
    *,
    plugins: PluginFactory,
    installer: Installer,
    reporter: Reporter,
    now: Callable[[], datetime],
    evidence: EvidenceFactory,
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
) -> AsyncIterator[RuntimeState]:
    pipe = Pipe.get(initial).open_storage()
    try:
        pipe.prepare_experience(installer=installer, reporter=reporter, now=now)
        pipe.construct_plugins(factory=plugins)
        await pipe.boot_plugins()
        pipe.load_configuration().open_client(factory=client_factory).bind_runtime(
            evidence=evidence
        )
        # Frontend mounts routers/publishes app.state within this resource lifetime.
        yield pipe.materialize()
    finally:
        try:
            await pipe.close_plugins()
        finally:
            await pipe.close_client()
