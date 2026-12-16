from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from backend_logic.llm.evidence.journal.event.observer import JournalEvents
from backend_logic.plugins.boot.contracts import BootReport
from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.build.contracts import UNKNOWN_BUILD, BuildInfo
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.setup.contracts import PresetLookup
from backend_logic.sessions.turn.execute.contracts import TurnSinks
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


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class PluginInstallBody:
    """Source PluginInstallRequest."""

    zip_path: str


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class PluginActivationBody:
    """Source PluginActivationRequest: `{}` activates the newest cached installation."""

    version: str | None = None
    sha256: str | None = None


# Source BaseModel: unknown fields are ignored, not rejected.
@pydantic_dataclass(config=ConfigDict(extra="ignore"))
class PluginUpdateBody:
    """Source PluginUpdateRequest: the exact reviewed curated release."""

    version: str
    sha256: str


class RestartRequester(Protocol):
    """Asks the serving process to exit with the supervisor's restart code.

    Called after the restart response was sent; returns at once (the server drains and
    exits on its own loop).
    """

    def request_restart(self) -> None: ...


@dataclass(frozen=True, repr=False)
class PluginPlatform:
    """The plugin platform of one application process (docs/design/plugins2.md section 6).

    `boot` is what this process booted with (the boot child's report, or `unbooted` when
    served without it); `data_root` holds the store; `catalog_root` is the bundled catalog;
    `spaces` are the plugin spaces (under the boot child, the host plugin code uses, so the
    config routes share its locks); `environment` installs plugin wheels.
    """

    boot: BootReport
    data_root: Path
    catalog_root: Path
    spaces: SpaceHost
    environment: WheelInstaller
    restart: RestartRequester


@dataclass(frozen=True, repr=False)
class AppDependencies:
    runtime: RuntimeState
    clock: Clock
    new_operation_id: Callable[[], str]
    new_session_id: Callable[[], str]
    # Owner-private journal binding for every synchronous event port (journal format 2).
    events: JournalEvents
    turn_sinks: TurnSinks
    preset_lookup: PresetLookup | None = None
    access_token: str = ""
    static_dir: Path | None = None
    build: BuildInfo = UNKNOWN_BUILD
    # None: an application without the plugin platform (component apps); its plugin and
    # Experience routes answer 503. `server.open_app` always provides one.
    plugins: PluginPlatform | None = None
