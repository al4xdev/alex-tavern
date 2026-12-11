from ...state.contracts import SessionState


async def run(initial: SessionState) -> None:
    """Core has nothing to do once the new session is durable.

    `initial` is a detached copy of the published canonical state (not viewer-projected),
    outside any session lock; changing it is never saved or seen by later steps.
    `sessions.start` notes any exception as post-commit and propagates it: the session
    exists and must not be started again.
    """
    return None
