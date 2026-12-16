from dataclasses import dataclass
from typing import Literal, NewType

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.history import InputHistory
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.perspective import PersonView

HistoryText = NewType("HistoryText", str)
type Kind = Literal["speech", "thought", "action"]


@dataclass(frozen=True, repr=False)
class Input:
    """Private projection input, not a model payload or a permission proof.

    Caller holds its session operation lock and selects ONLY this viewer's people.
    Names are used for identity replacement, never as another actor's fallback label.
    No control ownership, bodies, other minds or other viewers' memories are accepted.
    History's undo anchors must not participate in selection: only visible rows
    cross the first stage. This process never initializes/mutates a ledger or state.
    """

    history: InputHistory
    viewer_id: ActorId
    canonical_names: dict[ActorId, str]
    # None: the viewer has NO identity ledger yet (ref character.py:469 with
    # viewer_speaker_label, perspective.py:388-389): speakers keep canonical names and
    # content is projected in "unledgered" mode (IDs only). A ledger, even an empty
    # one, completes missing identities anonymously instead.
    people: dict[ActorId, PersonView] | None
    context_max: TokenCount | None
    output_tokens: TokenCount


@dataclass(frozen=True, repr=False)
class VisibleRow:
    turn_number: int
    speaker: ActorId | Literal["Narrator"]
    content: str
    kind: Kind
    confidential: bool


@dataclass(frozen=True, repr=False)
class ProjectedRow:
    turn_number: int
    speaker_label: str
    content: str
    kind: Kind
    confidential: bool
