from ..contracts import ReaderState


async def run(initial: ReaderState) -> ReaderState:
    """Core presents the projected state unchanged.

    Precondition: `initial` is already projected for its viewer (`reader.project`), so a
    wrapper only ever sees what that viewer may read. Callers (state read, setup, undo)
    map any exception to the output BoundaryError for "state"; nothing is retained.
    """
    return initial
