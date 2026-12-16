from ...state.contracts import SessionState


async def run(initial: SessionState) -> SessionState:
    """Core publishes the restored candidate unchanged.

    `initial` is the canonical state with the last input removed and its pre-input snapshot
    restored, still at the BASE revision, under the session lock. Whatever a wrapper
    returns gets the revision advance and the full state and presence admission, so an
    invalid change fails the undo with nothing written.
    """
    return initial
