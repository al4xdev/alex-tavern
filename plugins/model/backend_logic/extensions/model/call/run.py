import asyncio
from collections.abc import Awaitable, Callable

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

from ..contracts import Request
from .pipeline import Pipe


async def run(
    initial: Request,
    *,
    plugin_id: PluginId,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> JsonValue:
    """One structured-JSON model call for `plugin_id`, inside the current session operation.

    Order: operation scope (session, positive turn number, operation id) and request shape
    are admitted before anything is observed; the operation's model binding is captured
    once (the first plugin call of the operation captures it, later calls of the same
    operation reuse it); one `permission_access` `model.call` event is journaled per call,
    never per retry; the wire payloads are admitted; then the core logical call runs with
    agent `plugin:<plugin_id>`, whose evidence lands in the session journal. Returns the
    locally admitted JSON value. Admission, journal and model failures propagate unchanged.
    """
    # fmt: off
    pipe = (
        Pipe.get(initial, plugin_id=plugin_id)
            .admit_scope()
                .admit_shape()
                    .capture()
                        .record_access()
                            .decode_payloads()
                                .prepare_model()
    )
    # fmt: on
    await pipe.execute(sleep=sleep)
    return pipe.materialize()
