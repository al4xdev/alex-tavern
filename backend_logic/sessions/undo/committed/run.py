from ...state.contracts import SessionState


async def run(initial: SessionState) -> None:
    """Core has nothing to do once the undone state is durable.

    `initial` is a detached copy of the published canonical state (not viewer-projected),
    under the session lock, before the undo log entry (Source order). Changing it is never
    saved or presented.
    `sessions.undo` notes any exception as post-commit and propagates it: the undo must not
    be repeated.
    """
    return None
