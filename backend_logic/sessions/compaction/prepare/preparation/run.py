from backend_logic.roles.historian.summary.contracts import ModelCall

from ..assemble.contracts import HistoryEncoder
from ..progress.emitter import Emitter
from .contracts import BeforeCommit, Input, Output
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    call: ModelCall,
    before_commit: BeforeCommit,
    encode: HistoryEncoder,
    emitter: Emitter,
) -> Output:
    """The caller holds the session lock and publishes nothing from here.

    Like the Source, only the stages from the model call on report `failed`: a refusal to
    even start (checking, retention) raises without an event. The caller creates the emitter
    for this checkpoint id (with or without a sink) and keeps it for publication events.
    """
    pipe = Pipe.get(initial).check_window(emitter)
    if pipe.skipped:
        return pipe.materialize()
    pipe.announce()
    try:
        await pipe.summarize(call)
        pipe.draft()
        await pipe.before_commit(before_commit)
        # fmt: off
        return (
            pipe
                .assemble(encode)
                    .materialize()
        )
        # fmt: on
    except BaseException as error:
        pipe.fail(error)
        raise
