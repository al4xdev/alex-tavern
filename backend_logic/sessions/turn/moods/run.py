from backend_logic.sessions.state.contracts import SessionState

from .contracts import Input


async def run(initial: Input) -> SessionState:
    """Source `_stage_resolution` tail: apply the proposal's mood updates to the draft.

    Mutates and returns the same draft. Async although the core awaits nothing: it is the
    last stage of an accepted beat before the next one, so a wrapper may do awaited work
    on the draft here (docs/design/plugin-seams.md).
    """
    for actor_id, mood in (initial.proposal.mood_updates or {}).items():
        if actor_id in initial.state.characters:
            initial.state.characters[actor_id].mind.current_mood = mood
    return initial.state
