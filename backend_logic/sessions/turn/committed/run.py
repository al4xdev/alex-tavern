from ...state.contracts import SessionState


async def run(initial: SessionState) -> None:
    """Core has nothing to do once the turn (and its automatic compaction) is durable.

    `initial` is a detached copy of the published canonical state (not viewer-projected),
    still under the session lock and before presentation. Changing it is never saved or
    presented. `turn.execute`
    notes any exception as post-commit and propagates it: the turn must not be replayed.
    """
    return None
