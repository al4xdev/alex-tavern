from ....state.contracts import SessionState
from ..contracts import Restored


async def run(initial: SessionState, *, result: Restored) -> None:
    """Core has nothing to do once a compaction restore is durable and logged.

    Runs only for a restore that happened, under the session lock, after the restore log
    (Source order). `initial` is a detached copy of the published canonical state (not
    viewer-projected); changing it is never saved. `compaction.restore` notes any exception as
    post-commit and propagates it: the restore must not be repeated.
    """
    return None
