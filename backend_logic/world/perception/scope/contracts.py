from dataclasses import dataclass
from typing import Literal, NewType

from ...characters.contracts import ActorId
from ...fronts.contracts import EventKind
from ...scene.contracts import Scene

SourceIndex = NewType("SourceIndex", int)
type Subject = ActorId | Literal["Narrator"]


@dataclass(frozen=True, repr=False)
class ProposedEvent:
    source_index: SourceIndex
    kind: EventKind
    subject: Subject
    content: str
    witnesses: tuple[ActorId, ...]


@dataclass(frozen=True, repr=False)
class Input:
    """Typed canonical proposals AFTER public-name resolution, not foreign JSON.

    Scene is the OCCURRENCE/proposal epoch before applying proposed moves/links.
    Caller owns lock/cast/scene admission. This process neither applies canon nor
    grants content truth/privacy. No current-control input or mutable source map.
    """

    proposals: tuple[ProposedEvent, ...]
    scene: Scene
    cast: tuple[ActorId, ...]


@dataclass(frozen=True, repr=False)
class ScopedEvent:
    """Witness scope ONLY, never a confirmed occurrence or model-facing text.

    Text may still contain private thought/whisper material, canonical names and IDs.
    Physical acceptance, text guards, identity projection and role-specific selection
    remain separate owners. Subject is retained; persisted FrontEvent lacks this field
    and is not an interchangeable transient record. source_index refers to original
    wire position, not a later filtered position; downstream references must be remapped.
    """

    source_index: SourceIndex
    kind: EventKind
    subject: Subject
    content: str
    witnesses: tuple[ActorId, ...]
    # Distinct submitted string IDs excluding subject, NOT raw list length or a grant.
    proposed_witness_count: int
