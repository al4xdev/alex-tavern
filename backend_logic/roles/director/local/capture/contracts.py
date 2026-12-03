"""Private local capture: stable authors and complete detached D undo provenance.

Source32 flat per-record snapshots differ from D35 whole-input anchors. Output
rows are flat, but selected rows from one input share ONE detached before-image.
Frozen rows/tuples do not make the nested UndoSnapshot deeply immutable. None of
this private provenance is a whole-context model serialization contract.
"""

from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.history import AudienceOrigin, InputHistory, UndoSnapshot
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.direction.contracts import Direction
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.scene.contracts import Scene

type LocalContentType = Literal["speech", "thought", "action"]


@dataclass(frozen=True, repr=False)
class Input:
    """Caller supplies admitted history/world, not ownership or a mutable SessionState."""

    game_revision: int
    characters: dict[ActorId, Character]
    scene: Scene
    front_state: FrontState
    history: InputHistory
    direction: Direction | None
    front_id: str | None
    selected_event_ids: tuple[str, ...]
    public_story_summary: str


@dataclass(frozen=True, repr=False)
class CapturedActor:
    actor_id: ActorId
    personality: str
    mood: str


@dataclass(frozen=True, repr=False)
class CapturedRecord:
    speaker: ActorId
    content: str
    content_type: LocalContentType
    input_transformed: bool
    audience: tuple[ActorId, ...] | None
    audience_origin: AudienceOrigin


@dataclass(frozen=True, repr=False)
class CapturedHistoryRow:
    turn_number: int
    before: UndoSnapshot
    automatic_compaction_checkpoint_id: str | None
    record: CapturedRecord


@dataclass(frozen=True, repr=False)
class LocalContext:
    game_revision: int
    front_revision: int
    owner_front_id: str
    owner_front_reference: str
    actors: tuple[CapturedActor, ...]
    history: tuple[CapturedHistoryRow, ...]
    event_lines: tuple[str, ...]
    planning_lines: tuple[str, ...]
    public_story_summary: str
    selected_event_indexes: frozenset[int]
