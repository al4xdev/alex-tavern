from ..prepare.progress.emitter import Emitter
from .contracts import AfterCommit, CompactLog, Input, Output
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    log: CompactLog,
    after_commit: AfterCommit,
    emitter: Emitter,
) -> Output:
    """Source `_complete_compaction` (runner.py 3582-3615), strictly after publication.

    Nothing here may undo or repeat the commit. A failure keeps its type and gains a note;
    the caller must not report it as a failed compaction (the Source emitted no `failed`).
    """
    pipe = Pipe.get(initial)
    try:
        pipe.record(log)
        await pipe.notify(after_commit)
        # fmt: off
        return (
            pipe.announce(emitter)
                .materialize()
        )
        # fmt: on
    except BaseException as error:
        error.add_note("Compaction already committed; do not replay it")
        raise
