from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from backend_logic.llm.evidence.journal.event.observer import JournalEvents
from backend_logic.plugins.contracts import PluginId
from backend_logic.presentation.contracts import OutputFilter
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.setup.contracts import PresetLookup
from backend_logic.sessions.turn.execute.contracts import TurnHooks, TurnSinks
from backend_logic.sessions.turn.input.contracts import InputFilter
from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalKind

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class SceneSpecBody:
    """Source main.SceneInput: every field has the original wire default."""

    location: str = ""
    time_of_day: str = ""
    present_characters: list[str] = field(default_factory=list)
    physical_facts: dict[str, str] = field(default_factory=dict)
    zones: dict[str, list[str]] = field(default_factory=dict)
    positions: dict[str, str] = field(default_factory=dict)


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class CharacterMindBody:
    """Source main.CharacterMindInput."""

    name: str
    personality: str = ""
    knowledge: list[str] = field(default_factory=list)
    current_mood: str = ""


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class CharacterBodyBody:
    """Source main.CharacterBodyInput."""

    name: str
    physical_description: str = ""
    outfit: str = ""


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class CharacterBody:
    """Source main.CharacterInput: the canonical nested {mind, body} shape."""

    mind: CharacterMindBody
    body: CharacterBodyBody


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class PhysicalEntityBody:
    """Source main.PhysicalEntityInput; Literal fields are checked at ingestion."""

    entity_id: str
    key: str
    kind: PhysicalKind
    dimensions: dict[PhysicalDimension, str]
    scene_key: str | None = None


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class StartSessionBody:
    """Source main.StartSessionRequest. Omissions stay None; the logical start case
    resolves the named/default scenario, never this adapter."""

    controlled_character_id: str | None = None
    characters: dict[str, CharacterBody] | None = None
    scene: SceneSpecBody | None = None
    narrator_directives: str | None = None
    scenario_name: str | None = None
    character_preset_ids: dict[str, str] = field(default_factory=dict)
    physical_entities: list[PhysicalEntityBody] | None = None


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class PlayerTurnBody:
    speech: str = ""
    thought: str = ""
    action: str = ""
    force_speaker: str | None = None
    event: str = ""
    skip: bool = False
    audience: list[str] | None = None
    responding_to: str | None = None


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class PresenceBody:
    """Source PresenceUpdateRequest (StrictModel)."""

    present_characters: list[str]
    expected_revision: Annotated[int, Field(ge=0)]


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class SetupBody:
    """Source main.SessionSetupUpdateRequest."""

    controlled_character_id: str
    characters: dict[str, CharacterBody]
    scene: SceneSpecBody
    expected_revision: Annotated[int, Field(ge=0)]
    narrator_directives: str = ""
    character_preset_ids: dict[str, str] = field(default_factory=dict)


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class AvatarBody:
    """Source main.AvatarInput."""

    media_type: Literal["image/webp"]
    data_base64: str


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class PresetPutBody:
    """Source main.PresetPutRequest."""

    character: CharacterBody
    avatar: AvatarBody | None = None
    expected_revision: Annotated[int | None, Field(ge=1)] = None
    replace: bool = False


class PluginHostView(Protocol):
    loaded: list[PluginId]
    failed: list[PluginId]

    @property
    def disabled_for_boot(self) -> set[PluginId]: ...


@dataclass(frozen=True, repr=False)
class AppDependencies:
    runtime: RuntimeState
    clock: Clock
    new_operation_id: Callable[[], str]
    new_session_id: Callable[[], str]
    # Owner-private journal binding for every synchronous event port (journal format 2).
    events: JournalEvents
    turn_sinks: TurnSinks
    output_filter: OutputFilter | None = None
    input_filter: InputFilter | None = None
    turn_hooks: TurnHooks = field(default_factory=TurnHooks)
    preset_lookup: PresetLookup | None = None
    plugin_host: PluginHostView | None = None
    access_token: str = ""
    static_dir: Path | None = None
    version: str = "2.0.0-dev"
