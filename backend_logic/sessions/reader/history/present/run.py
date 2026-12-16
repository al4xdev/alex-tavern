from ...contracts import ReaderHistory


async def run(initial: list[ReaderHistory]) -> list[ReaderHistory]:
    """Core presents the projected rows unchanged.

    Precondition: the rows are already projected for the controlled actor and limited by
    the request. `reader.history` maps any exception to the output BoundaryError for
    "history"; nothing is retained.
    """
    return initial
