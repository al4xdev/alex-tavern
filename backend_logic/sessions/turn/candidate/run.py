from ...state.contracts import SessionState


async def run(initial: SessionState) -> SessionState:
    """Core publishes the turn candidate unchanged.

    `initial` is the whole-input canonical draft (not viewer-projected) after every beat
    and the post-turn observers, under the session lock, before the front admission and the
    single revision advance. A wrapper may change mind, scene or history text, but not the
    admitted physical state, front state or compaction stack: `turn.execute` refuses the
    turn, with nothing written, if those differ from what was admitted.
    """
    return initial
