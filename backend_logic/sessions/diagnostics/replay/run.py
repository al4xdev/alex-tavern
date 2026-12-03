from collections.abc import Callable

import httpx

from backend_logic.runtime.application.contracts import ModelBinding
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from .contracts import Input, Output
from .curl import CurlTransport
from .pipeline import Pipe


def curl_client() -> httpx.AsyncClient:
    """Replay-owned client for transport="curl"; no base URL, closed by run()."""
    return httpx.AsyncClient(
        transport=CurlTransport(
            executable="curl", max_time_seconds=300.0, capture_bytes=4 * 1024 * 1024
        )
    )


async def run(
    initial: Input,
    *,
    binding: ModelBinding,
    store: FileStore,
    locks: LockRegistry,
    new_operation_id: Callable[[], str],
    curl_client_factory: Callable[[], httpx.AsyncClient] = curl_client,
) -> Output:
    """POST /session/{id}/replay: explicit owner experiment through the EXISTING call owner.

    binding is captured by the caller at operation entry, before the session lock.
    The session lock is held for the whole experiment (source replay_recorded_call);
    evidence appends take only the journal lock, so they cannot deadlock with it.
    Spends real provider tokens when the active provider is real.
    """
    pipe = Pipe.get(initial, binding=binding)
    async with locks.session(initial.session_id):
        pipe.require_session(store=store)
        await pipe.select(store=store, locks=locks)
        pipe.check_target().prepare_variant()
        if initial.transport == "curl":
            async with curl_client_factory() as client:
                await pipe.dispatch(client=client, new_operation_id=new_operation_id)
        else:
            await pipe.dispatch(client=binding.client, new_operation_id=new_operation_id)
    return pipe.materialize()
