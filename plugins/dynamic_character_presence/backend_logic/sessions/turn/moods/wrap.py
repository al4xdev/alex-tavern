"""dev.alex-tavern.dynamic-character-presence: wraps
`backend_logic.sessions.turn.moods.run`.

After the core settles moods on the accepted beat's draft, applies the beat's presence
proposal to `scene.present_characters` (the turn's isolated draft: committed once with the
turn, captured by its undo snapshot) or journals why it was discarded. Physical and front
state are never touched, as this seam requires.
"""

from typing import Protocol

from backend_logic.extensions.character_presence import journal, slots
from backend_logic.extensions.character_presence.apply import run as applying
from backend_logic.extensions.character_presence.apply.contracts import Input as ApplyInput
from backend_logic.extensions.character_presence.contracts import (
    Applied,
    Change,
    Rejected,
    Unchanged,
)
from backend_logic.extensions.scope import current_or_none

from backend_logic.sessions.state.contracts import SessionState

from .contracts import Input


class Run(Protocol):
    async def __call__(self, initial: Input) -> SessionState: ...


def wrap(original_run: Run) -> Run:
    async def run(initial: Input) -> SessionState:
        state = await original_run(initial)
        scope = current_or_none()
        if scope is None or scope.kind != "turn" or not slots.proposal.is_set():
            return state
        proposal, roster = slots.proposal.get(), slots.roster.get()
        slots.proposal.clear()
        outcome: Applied | Rejected | Unchanged
        if isinstance(proposal, Change):
            outcome = applying.run(
                ApplyInput(state, proposal, tuple(initial.proposal.next_speakers))
            )
        else:
            outcome = proposal
        if isinstance(outcome, Applied):
            state.scene.present_characters = [*outcome.present, "Player"]
        if not isinstance(outcome, Unchanged):
            journal.record(outcome, roster, turn_number=scope.turn_number)
        return state

    return run
