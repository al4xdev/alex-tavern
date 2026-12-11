from ..prepare.progress.emitter import Emitter
from .contracts import CompactLog, Input, Output
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    log: CompactLog,
    emitter: Emitter,
) -> Output:
    """Source `_complete_compaction` (runner.py 3582-3615) minus its after-commit hook,
    strictly after publication and still under the caller's session lock.

    Async although nothing here awaits: it is the post-commit stage of both compaction
    flows, so a wrapper may do awaited work after the commit (docs/design/plugin-seams.md).
    Nothing here may undo or repeat the commit. A failure keeps its type and gains a note;
    the caller must not report it as a failed compaction (the Source emitted no `failed`).
    """
    pipe = Pipe.get(initial)
    try:
        # fmt: off
        return (
            pipe.record(log)
                .announce(emitter)
                    .materialize()
        )
        # fmt: on
    except BaseException as error:
        error.add_note("Compaction already committed; do not replay it")
        raise
