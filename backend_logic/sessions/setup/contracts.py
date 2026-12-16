from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene

from ..reader.contracts import ReaderState
from ..state.contracts import SessionId

type SetupField = Literal[
    "characters",
    "scene",
    "narrator_directives",
    "character_preset_ids",
    "controlled_character_id",
]


@dataclass(frozen=True, repr=False)
class Input:
    session_id: SessionId
    characters: dict[ActorId, Character]
    scene: Scene
    narrator_directives: str
    character_preset_ids: dict[ActorId, PresetName]
    controlled_character_id: ActorId
    expected_revision: int


class PresetLookup(Protocol):
    async def exists(self, preset_name: PresetName) -> bool: ...


@dataclass(frozen=True)
class SetupChangeRecord:
    """Source `log_session_setup_change` fields."""

    session_id: SessionId
    revision: int
    fields: tuple[SetupField, ...]
    turn_number: int


class SetupChangeLog(Protocol):
    def record(self, entry: SetupChangeRecord) -> None: ...


@dataclass(frozen=True, repr=False)
class Output:
    changed: bool
    state: ReaderState
