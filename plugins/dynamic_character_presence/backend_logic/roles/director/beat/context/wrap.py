"""dev.alex-tavern.dynamic-character-presence: wraps
`backend_logic.roles.director.beat.context.run`.

Inside a turn with the setting on, captures this beat's roster for the schema and decode
wrappers and prepends the PRESENCE line (the Source put plugin lines before the decision
lines). Otherwise it clears the roster so no later wrapper of the beat acts. Either way a
proposal left by an earlier beat of the turn is dropped first.
"""

from typing import Protocol

from backend_logic.extensions.character_presence import slots
from backend_logic.extensions.character_presence.capture import run as capturing
from backend_logic.extensions.character_presence.describe import run as describing
from backend_logic.extensions.character_presence.settings import narrator_may_change_presence
from backend_logic.extensions.scope import current_or_none

from .contracts import Input


class Run(Protocol):
    def __call__(self, initial: Input) -> tuple[str, ...]: ...


def wrap(original_run: Run) -> Run:
    def run(initial: Input) -> tuple[str, ...]:
        lines = original_run(initial)
        scope = current_or_none()
        if scope is None or scope.kind != "turn":
            return lines
        # A new beat: whatever an earlier beat of this turn proposed (an empty beat that
        # never reached moods, or a call that skipped decode) must not leak into this one.
        slots.proposal.clear()
        if not narrator_may_change_presence():
            slots.roster.clear()
            return lines
        roster = capturing.run(initial.references)
        slots.roster.set(roster)
        return (describing.run(roster), *lines)

    return run
