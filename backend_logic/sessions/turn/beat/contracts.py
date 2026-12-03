from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.roles.director.physical.capture.contracts import PhysicalContext
from backend_logic.roles.director.planning.decisions.capture.contracts import DecisionContext
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId


@dataclass(repr=False)
class SchemaExtension:
    properties: dict[str, JsonValue] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)


class NarratorContextHook(Protocol):
    async def __call__(
        self, lines: list[str], state: SessionState, turn_number: int, /
    ) -> list[str]: ...


class NarratorSchemaHook(Protocol):
    async def __call__(
        self, extension: SchemaExtension, state: SessionState, turn_number: int, /
    ) -> SchemaExtension: ...


class NarratorCallHook(Protocol):
    async def __call__(
        self,
        inner: Callable[[], Awaitable[DirectorBeatProposal]],
        state: SessionState,
        turn_number: int,
        /,
    ) -> DirectorBeatProposal: ...


class NarratorOutputHook(Protocol):
    async def __call__(
        self,
        proposal: DirectorBeatProposal,
        state: SessionState,
        turn_number: int,
        /,
    ) -> DirectorBeatProposal: ...


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    step: int
    forced_speaker: ActorId | Literal["Narrator"] | None
    hint: str
    hint_is_control: bool
    front_id: str | None
    selected_event_ids: tuple[str, ...]
    physical_context: PhysicalContext
    decision_context: DecisionContext
    output_tokens: TokenCount
