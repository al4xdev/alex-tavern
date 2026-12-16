from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.scene.contracts import Scene


@dataclass(frozen=True, repr=False)
class Input:
    """Caller owns its isolated state/lock. No control ownership crosses this boundary.

    These are private program inputs, NOT a model payload. Physical registry
    admission is the caller's prerequisite; capture validates the front graph.
    No state mutation, publication, textual effects or I/O are permitted here.
    """

    game_revision: int
    characters: dict[ActorId, Character]
    scene: Scene
    front_state: FrontState
    durable_state: DurableState
    front_id: str | None


@dataclass(frozen=True, repr=False)
class CapturedDecision:
    decision_id: str
    front_id: str | None
    actor_id: ActorId
    question: str
    depends_on: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class DecisionContext:
    """Frozen program capture, including private IDs; never serialize as model context.

    Public line projection is a separate process and must omit dependencies with
    no public event reference. Actor references come from mind.name, not body.name.
    """

    game_revision: int
    front_revision: int
    owner_front_id: str | None
    owner_front_reference: str | None
    actors: tuple[tuple[ActorId, str], ...]
    pending: tuple[CapturedDecision, ...]
    event_references: tuple[tuple[str, str], ...]
