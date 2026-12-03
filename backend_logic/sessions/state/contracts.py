"""Full private state boundary traced to models.GameState, not a prompt/public DTO.

No defaults are invented for loaded records. Schema35 groups inputs with stable authors;
no migration is provided. Codecs remain separate. Source timestamps remain lexical
strings, not UTC-normalized values.
"""

from dataclasses import dataclass
from typing import NewType

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.characters.disposition import Dispositions
from backend_logic.world.characters.perspective import Perspective
from backend_logic.world.direction.contracts import Direction
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.scene.contracts import Scene

from .extensions import PluginDocuments
from .history import CompactionEntry, InputHistory, PresenceEdit, WatcherState

SessionId = NewType("SessionId", str)


@dataclass(frozen=True, repr=False)
class ControlOwnership:
    controlled_character_id: ActorId


@dataclass(repr=False)
class SessionState:
    session_id: SessionId
    characters: dict[ActorId, Character]
    control: ControlOwnership
    scene: Scene
    history: InputHistory
    created_at: str
    narrator_directives: str
    story_summary: str
    revision: int
    plugin_state: PluginDocuments
    compaction_stack: list[CompactionEntry]
    character_preset_ids: dict[ActorId, PresetName]
    scenario_source_id: str
    presence_edit_stack: list[PresenceEdit]
    character_perspectives: dict[ActorId, Perspective]
    turns_since_injected_event: int
    direction: Direction | None
    narrative_tick: int
    watcher: WatcherState
    dispositions: Dispositions
    durable_state: DurableState
    front_state: FrontState
    schema_version: int
