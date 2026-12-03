"""Schema35 whole-input history with stable historical authors introduced in34.

Compacted prefix identity survives an empty undo suffix. No synthetic narration,
parallel anchor store or independently incremented current-turn counter.
"""

from dataclasses import dataclass
from typing import Literal

from backend_logic.world.characters.contracts import ActorId, Body
from backend_logic.world.characters.disposition import Dispositions
from backend_logic.world.characters.perspective import Perspective
from backend_logic.world.direction.contracts import Direction
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.scene.contracts import Scene

from .extensions import PluginDocuments

type ContentType = Literal["speech", "thought", "narration", "action"]
type AudienceOrigin = Literal["whisper", "zone", "cluster"]


@dataclass(frozen=True, repr=False)
class CompactionEntry:
    checkpoint_id: str
    parent_id: str | None
    trigger: Literal["manual", "automatic"]
    created_at: str
    cutoff_turn_number: int
    max_turn_number: int
    committed_revision: int


@dataclass(frozen=True, repr=False)
class PresenceEdit:
    edit_id: str
    created_at: str
    origin: Literal["human"]
    before: list[ActorId | Literal["Player"]]
    after: list[ActorId | Literal["Player"]]
    committed_revision: int
    front_state_before: FrontState
    front_state_after: FrontState


@dataclass(repr=False)
class WatcherState:
    quiet_turns: int
    last_intervention_tick: int
    silence_spent: bool


@dataclass(repr=False)
class UndoSnapshot:
    # Source runner._undo_anchor/_stamp_undo_anchor: one pre-input anchor, not per beat.
    scene: Scene
    turns_since_injected_event: int
    bodies: dict[ActorId, Body]
    moods: dict[ActorId, str]
    plugins: PluginDocuments
    perspectives: dict[ActorId, Perspective]
    dispositions: Dispositions
    narrative_tick: int
    direction: Direction | None
    durable_state: DurableState
    front_state: FrontState
    presence_edits: list[PresenceEdit]
    watcher: WatcherState


@dataclass(repr=False)
class HistoryRecord:
    # Historical identity, never inferred from current control or a model-facing label.
    # Scene's program-only Player sentinel is deliberately a different contract.
    speaker: ActorId | Literal["Narrator"]
    content: str
    content_type: ContentType
    input_transformed: bool
    audience: list[ActorId] | None
    audience_origin: AudienceOrigin


@dataclass(repr=False)
class InputRecord:
    turn_number: int
    before: UndoSnapshot
    automatic_compaction_checkpoint_id: str | None
    records: list[HistoryRecord]


@dataclass(repr=False)
class InputHistory:
    # Inputs through this number exist in the compacted prefix, not the undo suffix.
    compacted_through: int
    inputs: list[InputRecord]

    @property
    def current_turn_number(self) -> int:
        return self.inputs[-1].turn_number if self.inputs else self.compacted_through

    def validate(self) -> None:
        if type(self.compacted_through) is not int or self.compacted_through < 0:
            raise ValueError("Compacted input boundary must be a nonnegative integer")
        expected = self.compacted_through + 1
        for item in self.inputs:
            if type(item.turn_number) is not int or item.turn_number != expected:
                raise ValueError("Retained inputs must be contiguous after the compacted boundary")
            for record in item.records:
                # ActorId is nominal only to the compiler; it cannot admit this marker.
                if record.speaker == "Player":
                    raise ValueError("History requires a stable historical author, not Player")
            expected += 1
