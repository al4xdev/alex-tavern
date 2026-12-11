from ...contracts import SuggestionsPayload


async def run(initial: SuggestionsPayload) -> SuggestionsPayload:
    """Core presents the suggestions unchanged.

    The payload is the controlled actor's own suggestions, already retained (a retry
    calls this again from the retained payload). `presentation.present` maps any
    exception to the output BoundaryError carrying the retained operation id.
    """
    return initial
