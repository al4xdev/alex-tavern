from dataclasses import dataclass, field
from typing import Protocol

from backend_logic.catalog.presets.contracts import PresetName, PresetView
from backend_logic.catalog.scenarios.contracts import PhysicalEntityDefinition
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene

from ..state.contracts import SessionId, SessionState


@dataclass(repr=False)
class Input:
    """The start request as submitted (ref main.py StartSessionRequest, 341-350).

    Omissions stay explicit: `None` means "not supplied", which lets a named or
    default scenario fill the field during request resolution. An empty
    `characters` mapping is treated like an omitted one, as ref `if req.characters`.
    """

    characters: dict[ActorId, Character] | None = None
    scene: Scene | None = None
    controlled_character_id: ActorId | None = None
    narrator_directives: str | None = None
    scenario_name: str | None = None
    character_preset_ids: dict[ActorId, PresetName] = field(default_factory=dict)
    physical_entities: list[PhysicalEntityDefinition] | None = None


@dataclass(repr=False)
class Setup:
    """Resolved session configuration (ref main.py:582-603 `cfg`), seen by SESSION_START.

    `characters`/`scene`/`physical_entities` remain None when neither the request nor
    its scenario supplied them; Runner.start_session then applies its own defaults.
    """

    characters: dict[ActorId, Character] | None
    scene: Scene | None
    controlled_character_id: ActorId | None
    narrator_directives: str
    character_preset_ids: dict[ActorId, PresetName]
    scenario_source_id: str
    physical_entities: list[PhysicalEntityDefinition] | None


class ScenarioNotFoundError(LookupError):
    """A named scenario exists neither as a user nor a builtin scenario (ref main.py:512-516)."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Scenario '{name}' not found.")
        self.name = name


class PresetReader(Protocol):
    async def read(self, name: PresetName) -> PresetView | None: ...


class SessionStartHook(Protocol):
    async def __call__(self, initial: Setup, /) -> Setup: ...


class BeforeCommitHook(Protocol):
    async def __call__(self, candidate: SessionState, /) -> SessionState: ...


class AfterCommitHook(Protocol):
    async def __call__(self, committed: SessionState, /) -> None: ...


@dataclass(frozen=True)
class ContractWarningRecord:
    session_id: SessionId
    phrases: tuple[str, ...]


class ContractWarningLog(Protocol):
    def record(self, entry: ContractWarningRecord) -> None: ...
