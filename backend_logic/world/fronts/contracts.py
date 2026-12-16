"""Known records from narrative_fronts.py16–103; identity/revision links need admission."""

from dataclasses import dataclass
from typing import Literal

from ..characters.contracts import ActorId
from ..physical.receipts import PhysicalCondition, PhysicalReceipt

type FrontStatus = Literal["active", "suspended", "closed"]
type BeatStatus = Literal["active", "completed", "abandoned", "replaced", "suspended"]
type EventKind = Literal[
    "observation", "audible_speech", "identity_claim", "physical_outcome", "scene_change"
]


@dataclass(repr=False)
class PendingDecision:
    decision_id: str
    front_id: str | None
    actor_id: ActorId
    question: str
    depends_on: list[str]
    status: Literal["pending", "answered", "invalidated"]
    resolution_event_id: str | None
    reason: str


@dataclass(repr=False)
class FrontBeat:
    beat_id: str
    objective: str
    exit_condition: str
    status: BeatStatus
    evidence_event_ids: list[str]
    resolutions_elapsed: int
    budget_resolutions: int
    physical_conditions: list[PhysicalCondition]
    attained_conditions: list[PhysicalCondition]
    disposition_reason: str
    successor_ids: list[str]


@dataclass(repr=False)
class NarrativeFront:
    front_id: str
    label: str
    situation: str
    participants: list[ActorId]
    status: FrontStatus
    fact_references: list[str]
    beats: list[FrontBeat]


@dataclass(repr=False)
class FrontEvent:
    event_id: str
    origin_front_id: str | None
    affected_front_ids: list[str]
    event_kind: EventKind
    physical_changes: list[PhysicalReceipt]
    content: str
    public_reference: str
    witness_ids: list[ActorId]
    delivered_front_ids: list[str]
    turn_number: int


@dataclass(repr=False)
class FrontState:
    revision: int
    fronts: list[NarrativeFront]
    events: list[FrontEvent]
    decisions: list[PendingDecision]
    scheduler_cursor: str | None
