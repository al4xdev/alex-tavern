from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime

import httpx

from ..bootstrap.experience.contracts import Installer, Reporter
from .contracts import EvidenceFactory, Input, RuntimeState
from .pipeline import Pipe


@asynccontextmanager
async def run(
    initial: Input,
    *,
    installer: Installer,
    reporter: Reporter,
    now: Callable[[], datetime],
    evidence: EvidenceFactory,
    client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
) -> AsyncIterator[RuntimeState]:
    pipe = Pipe.get(initial).open_storage()
    try:
        # fmt: off
        (
            pipe.prepare_experience(installer=installer, reporter=reporter, now=now)
                .register_providers()
                    .load_configuration()
                        .open_client(factory=client_factory)
                            .bind_runtime(evidence=evidence)
        )
        # fmt: on
        # Frontend mounts routers/publishes app.state within this resource lifetime.
        yield pipe.materialize()
    finally:
        await pipe.close_client()
