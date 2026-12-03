from dataclasses import dataclass, field
from typing import Literal

from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ScopedEvent

from .contracts import Input, SpeakerResponse, SpeechIntent

type Stage = Literal["empty", "admitted", "queued", "resolved"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    callable_speakers: tuple[ActorId, ...] = field(default_factory=tuple)
    pruned_events: tuple[ScopedEvent, ...] = field(default_factory=tuple)
    admissible_intents: tuple[SpeechIntent, ...] = field(default_factory=tuple)
    responses: list[SpeakerResponse] = field(default_factory=list)
    records: list[HistoryRecord] = field(default_factory=list)
    stage: Stage = "empty"
