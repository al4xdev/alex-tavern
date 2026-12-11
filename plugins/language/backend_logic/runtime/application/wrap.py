from collections.abc import AsyncIterator, Callable

# The core run is an @asynccontextmanager function: its exact return type is this class.
from contextlib import _AsyncGeneratorContextManager, asynccontextmanager
from datetime import datetime
from typing import Protocol

import httpx
from backend_logic.extensions.language.runtimes import serving

from backend_logic.runtime.application.contracts import EvidenceFactory, Input, RuntimeState
from backend_logic.runtime.bootstrap.experience.contracts import Installer, Reporter


class Application(Protocol):
    def __call__(
        self,
        initial: Input,
        *,
        installer: Installer,
        reporter: Reporter,
        now: Callable[[], datetime],
        evidence: EvidenceFactory,
        client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
    ) -> _AsyncGeneratorContextManager[RuntimeState, None]: ...


def wrap(original_run: Application) -> Application:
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
        async with original_run(
            initial,
            installer=installer,
            reporter=reporter,
            now=now,
            evidence=evidence,
            client_factory=client_factory,
        ) as runtime:
            # Recorded only while the runtime serves: it is forgotten before the core
            # invalidates availability and closes the client.
            with serving(runtime):
                yield runtime

    return run
