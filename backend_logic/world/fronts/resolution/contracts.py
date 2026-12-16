from dataclasses import dataclass
from enum import StrEnum

from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.roles.director.planning.decisions.capture.contracts import DecisionContext
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.physical.receipts import PhysicalCondition, PhysicalReceipt

from ..contracts import FrontEvent, FrontState


class StopReason(StrEnum):
    CONTROLLED_ACTOR = "controlled_actor_requested"
    NOTHING_ELIGIBLE = "nothing_eligible"
    BUDGET_REACHED = "operational_budget_reached"
    FAILURE = "resolution_failure"


@dataclass(frozen=True)
class PhysicalAttainment:
    condition: PhysicalCondition
    event_id: str


@dataclass(frozen=True)
class FrontRequest:
    """Explicit routing/consequence declaration (ref front_scheduler.FrontRequest)."""

    front_id: str | None
    actor_id: ActorId | None = None
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoundCandidate:
    front_id: str | None
    priority: int
    actor_ids: tuple[ActorId, ...]
    decision_ids: tuple[str, ...]
    event_ids: tuple[str, ...]


@dataclass(frozen=True)
class RoundSelection:
    revision: int
    candidates: tuple[RoundCandidate, ...]
    stop_reason: StopReason | None
    returning_actor_ids: tuple[ActorId, ...] = ()


@dataclass(frozen=True)
class DecisionResponse:
    decision_id: str
    front_id: str | None
    actor_id: ActorId
    resolution_event_id: str


@dataclass(frozen=True, repr=False)
class PreparedDecisionResponses:
    game_revision: int
    before: FrontState
    after: FrontState
    allowed_actor_ids: frozenset[ActorId]
    required_generated_actor_ids: frozenset[ActorId]


@dataclass(frozen=True, repr=False)
class AdmitFrontEvents:
    front_state: FrontState
    proposal: DirectorBeatProposal
    front_id: str | None
    step: int
    receipts_by_event: dict[int, list[PhysicalReceipt]]


@dataclass(frozen=True, repr=False)
class StageFrontResolution:
    front_state: FrontState
    durable_state: DurableState
    character_ids: frozenset[ActorId]
    front_id: str | None
    events: list[FrontEvent]
    step: int
    attainments: tuple[PhysicalAttainment, ...] = ()


@dataclass(frozen=True, repr=False)
class StageDecisionRequests:
    revision: int
    front_state: FrontState
    durable_state: DurableState
    characters_present: frozenset[ActorId]
    character_ids: frozenset[ActorId]
    proposal: DirectorBeatProposal
    context: DecisionContext
    accepted_events: list[FrontEvent]
    step: int


@dataclass(frozen=True, repr=False)
class PrepareDecisionResponses:
    revision: int
    front_state: FrontState
    durable_state: DurableState
    character_ids: frozenset[ActorId]
    proposal: DirectorBeatProposal
    context: DecisionContext
    accepted_events: list[FrontEvent]
    step: int
    responding_to: str | None = None
    responding_actor_id: ActorId | None = None


@dataclass(frozen=True, repr=False)
class AttestDecisionResponses:
    revision: int
    front_state: FrontState
    prepared: PreparedDecisionResponses
    generated_actor_ids: frozenset[ActorId] = frozenset()


@dataclass(frozen=True, repr=False)
class AcknowledgeDraft:
    front_state: FrontState
    selection: RoundSelection
    accepted_front_ids: frozenset[str | None]
    character_ids: frozenset[ActorId]
    fact_references: frozenset[str]
    responses: tuple[DecisionResponse, ...] = ()


@dataclass(frozen=True, repr=False)
class SelectRound:
    """Ref front_scheduler.select_round: capture eligible work once per round.

    Budget counts admitted resolutions supplied by the caller, never attempts.
    """

    front_state: FrontState
    character_ids: frozenset[ActorId]
    fact_references: frozenset[str]
    external_requests: tuple[FrontRequest, ...] = ()
    scheduled_requests: tuple[FrontRequest, ...] = ()
    controlled_actor_ids: frozenset[ActorId] = frozenset()
    responding_to: str | None = None
    accepted_resolutions: int = 0
    operational_budget: int = 6


type Input = (
    SelectRound
    | AdmitFrontEvents
    | StageFrontResolution
    | StageDecisionRequests
    | PrepareDecisionResponses
    | AttestDecisionResponses
    | AcknowledgeDraft
)


@dataclass(frozen=True, repr=False)
class Output:
    events: list[FrontEvent] | None = None
    front_state: FrontState | None = None
    prepared: PreparedDecisionResponses | None = None
    selection: RoundSelection | None = None
