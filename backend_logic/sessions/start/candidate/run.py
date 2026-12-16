from ...state.contracts import SessionState


async def run(initial: SessionState) -> SessionState:
    """Core starts the drafted session unchanged.

    `initial` is the complete canonical draft (not viewer-projected) at revision 0, before
    physical and state admission and before the only write. A wrapper may change it or
    return another state; whatever it returns is admitted like the core draft, so an
    invalid change fails the start with nothing written.
    """
    return initial
