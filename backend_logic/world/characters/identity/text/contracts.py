from dataclasses import dataclass
from typing import Literal

from ...contracts import ActorId
from ...perspective import PersonView


@dataclass(frozen=True, repr=False)
class Input:
    # No bodies, thoughts, memory ledger or control ownership cross this boundary.
    text: str
    canonical_names: dict[ActorId, str]
    people: dict[ActorId, PersonView]
    viewer_id: ActorId
    # Only proven reader_state58–77 consumers. Prose requires complete other-actor
    # identities; label receives already authorized viewer labels, not world prose.
    # "unledgered" is a viewer WITHOUT an identity ledger (ref perspective.py
    # project_text_for_viewer with perspective None, 416-436): people must be empty,
    # canonical names stay as written and only declared actor IDs are replaced
    # (self -> own canonical name, others -> 'an unfamiliar person').
    mode: Literal["prose", "label", "unledgered"]
