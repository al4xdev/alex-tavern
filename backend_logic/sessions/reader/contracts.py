"""Reader allowlist from reader_state.py212–230. Routing keys are not prose labels.

Internal Python spelling is not an HTTP encoder. No minds, memories, snapshots,
direction, canonical physical facts or ownership marker belong in these records.
"""

from dataclasses import dataclass
from typing import Literal

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import EventKind
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalState

from ..state.contracts import SessionId
from ..state.history import AudienceOrigin, ContentType


@dataclass(frozen=True)
class ReaderActor:
    routing_id: ActorId
    label: str


@dataclass
class ReaderHistory:
    turn_number: int
    speaker: str
    speaker_routing_id: ActorId | None
    content: str
    content_type: ContentType
    audience: list[str] | None
    audience_origin: AudienceOrigin
    input_transformed: bool


@dataclass
class ReaderScene:
    location: str
    time_of_day: str
    present_characters: list[str]
    positions: dict[str, str]
    zones: dict[str, list[str]]


@dataclass(frozen=True)
class ReaderDecision:
    responding_to: str
    question: str
    source_refs: list[str]


@dataclass(frozen=True)
class ReaderEvent:
    occurrence_key: str
    source_reference: str
    source_front: str | None
    event_kind: EventKind
    content: str
    audience_names: list[str]
    turn_number: int


@dataclass(frozen=True)
class ObservedTag:
    entity_key: str
    dimension: PhysicalDimension
    value: PhysicalState
    knowledge_kind: Literal["observation"]
    source_reference: str


@dataclass
class ReaderState:
    session_id: SessionId
    viewer: ReaderActor
    actors: list[ReaderActor]
    pending_decisions: list[ReaderDecision]
    revision: int
    scene: ReaderScene
    history: list[ReaderHistory]
    tags: list[ObservedTag]
    events: list[ReaderEvent]
    can_undo: bool
    compaction_depth: int
