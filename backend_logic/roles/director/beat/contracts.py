from dataclasses import dataclass, field
from typing import Literal, Protocol

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.roles.director.local.capture.contracts import LocalContext
from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.roles.director.planning.decisions.capture.contracts import DecisionContext
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.history import InputHistory
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.direction.contracts import Direction
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.perception.scope.contracts import ScopedEvent
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalKind, PhysicalState
from backend_logic.world.scene.contracts import Scene

AGENT = "director"
MAX_SPEAKERS_PER_TURN = 3

HINT_CORRECTION = (
    "\nCORRECTION: your perception_events did not contain the UPCOMING EVENT "
    "you were given. It is not optional and it does not wait for a better "
    "moment. Return the decision again with that event in perception_events and "
    "set manifested_event_index to its zero-based occurrence. Describe it as a "
    "witness would perceive it, and resolve "
    "the final HISTORY action in the events that follow it.\n"
)


class ModelCall(Protocol):
    async def __call__(self, request: ModelInput) -> CallOutput:
        """Caller-bound runtime model service."""
        ...


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    turn_number: int
    characters: dict[ActorId, Character]
    scene: Scene
    history: InputHistory
    story_summary: str
    narrator_directives: str
    forced_speaker: ActorId | Literal["Narrator"] | None
    narrator_hint: str
    hint_is_control_signal: bool
    output_tokens: TokenCount
    physical_context: PhysicalContext
    decision_context: DecisionContext
    local_context: LocalContext | None = None
    direction: Direction | None = None
    front_state: FrontState = field(default_factory=lambda: FrontState(0, [], [], [], None))
    extra_context: tuple[str, ...] = ()
    extra_schema_properties: dict[str, JsonValue] = field(default_factory=dict)
    extra_schema_required: tuple[str, ...] = ()
    front_id: str | None = None


@dataclass(frozen=True, repr=False)
class ConsultedRef:
    entity_key: str
    dimension: PhysicalDimension


@dataclass(frozen=True, repr=False)
class PhysicalRead:
    entity_key: str
    dimension: PhysicalDimension
    state: PhysicalState


@dataclass(frozen=True, repr=False)
class PhysicalRegistrationProposal:
    entity_key: str
    kind: PhysicalKind
    scene_key: str | None
    scope: str | None
    dimensions: dict[PhysicalDimension, PhysicalState]
    perception_event_index: int


@dataclass(frozen=True, repr=False)
class PhysicalTransitionProposal:
    entity_key: str
    dimension: PhysicalDimension
    from_state: PhysicalState
    to_state: PhysicalState
    perception_event_index: int


@dataclass(frozen=True, repr=False)
class BodyUpdateProposal:
    actor_ref: ActorId
    field: Literal["outfit", "physical_description"]
    before: str
    after: str
    perception_event_index: int


@dataclass(repr=False)
class PhysicalProposal:
    base_revision: int
    base_front_revision: int
    owner_front: str | None
    consulted_refs: list[ConsultedRef]
    reads: list[PhysicalRead]
    registrations: list[PhysicalRegistrationProposal]
    transitions: list[PhysicalTransitionProposal]
    body_updates: list[BodyUpdateProposal]


@dataclass(frozen=True, repr=False)
class DecisionRequestProposal:
    actor_ref: ActorId
    question: str
    depends_on_event_indices: list[int]


@dataclass(frozen=True, repr=False)
class DecisionResponseProposal:
    actor_ref: ActorId
    question: str
    resolution_event_index: int


@dataclass(repr=False)
class DirectorBeatProposal:
    next_speakers: list[ActorId | Literal["Narrator"]]
    perception_events: list[ScopedEvent]
    scene_update: dict[str, str | None] | None
    mood_updates: dict[ActorId, str] | None
    physical_proposal: PhysicalProposal
    zone_moves: dict[ActorId, str]
    zone_link_updates: dict[str, list[str]]
    decision_requests: list[DecisionRequestProposal]
    decision_responses: list[DecisionResponseProposal]
    time_skip_ticks: int
    time_skip_summary: str
    manifested_event_index: int | None
    blocking: dict[ActorId, str]
    extensions: dict[str, JsonValue]
