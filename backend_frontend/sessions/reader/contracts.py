"""Closed wire fields consumed by static/api.js:validateReaderState."""

from typing import Literal, TypedDict

from backend_logic.sessions.state.history import AudienceOrigin, ContentType
from backend_logic.world.fronts.contracts import EventKind
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalState


class ActorDocument(TypedDict):
    routingId: str
    label: str


class HistoryDocument(TypedDict):
    turn_number: int
    speaker: str
    speakerRoutingId: str | None
    content: str
    content_type: ContentType
    audience: list[str] | None
    audience_origin: AudienceOrigin
    input_transformed: bool


class SceneDocument(TypedDict):
    location: str
    time_of_day: str
    present_characters: list[str]
    positions: dict[str, str]
    zones: dict[str, list[str]]


class DecisionDocument(TypedDict):
    respondingTo: str
    question: str
    sourceRefs: list[str]


class EventDocument(TypedDict):
    occurrenceKey: str
    sourceReference: str
    sourceFront: str | None
    eventKind: EventKind
    content: str
    audienceNames: list[str]
    turn_number: int


class TagDocument(TypedDict):
    entityKey: str
    dimension: PhysicalDimension
    value: PhysicalState
    knowledgeKind: Literal["observation"]
    sourceReference: str


class ReaderStateDocument(TypedDict):
    session_id: str
    viewer: ActorDocument
    actors: list[ActorDocument]
    pendingDecisions: list[DecisionDocument]
    revision: int
    scene: SceneDocument
    history: list[HistoryDocument]
    tags: list[TagDocument]
    events: list[EventDocument]
    canUndo: bool
    compactionDepth: int
