"""dev.alex-tavern.dynamic-character-presence: wraps
`backend_logic.roles.director.beat.decode.run`.

Removes `presence_update` from the admitted document before the strict core decoder and
keeps it, read against the beat's roster, for the moods wrapper. Without a roster the
document goes through untouched (the core refuses the field if a model invents it).
"""

from dataclasses import replace
from typing import Protocol

from backend_logic.extensions.character_presence import slots
from backend_logic.extensions.character_presence.contracts import FIELD
from backend_logic.extensions.character_presence.read import run as reading
from backend_logic.extensions.character_presence.read.contracts import Input as ReadInput
from backend_logic.extensions.scope import current_or_none

from ..contracts import DirectorBeatProposal
from .contracts import Input


class Run(Protocol):
    def __call__(self, initial: Input) -> DirectorBeatProposal: ...


def wrap(original_run: Run) -> Run:
    def run(initial: Input) -> DirectorBeatProposal:
        scope = current_or_none()
        if scope is None or scope.kind != "turn":
            return original_run(initial)
        if not slots.roster.is_set() or FIELD not in initial.document:
            slots.proposal.clear()
            return original_run(initial)
        rest = dict(initial.document)
        value = rest.pop(FIELD)
        decoded = original_run(replace(initial, document=rest))
        # Kept only once the core accepted the rest of the response.
        slots.proposal.set(reading.run(ReadInput(value, slots.roster.get())))
        return decoded

    return run
