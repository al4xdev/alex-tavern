from ...contracts import OpeningSuggestionsPayload


async def run(initial: OpeningSuggestionsPayload) -> OpeningSuggestionsPayload:
    """Core presents the opening suggestions unchanged.

    The payload is already retained (a retry calls this again from the retained
    payload). `presentation.present` maps any exception to the output BoundaryError
    carrying the retained operation id.
    """
    return initial
