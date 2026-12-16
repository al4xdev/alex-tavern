from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId

from ..contracts import Change


@dataclass(frozen=True, repr=False)
class Input:
    """The accepted beat's draft (after its narration, replies and moods) and its proposal.

    `speakers` is the beat's admitted routing (`proposal.next_speakers`): those actors were
    already answered under the old presence, so one of them leaving in the same beat
    contradicts the beat itself. Read only: the caller writes an `Applied` result.
    """

    state: SessionState
    change: Change
    speakers: tuple[ActorId | Literal["Narrator"], ...]
