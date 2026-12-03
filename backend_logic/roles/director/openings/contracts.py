from dataclasses import dataclass
from typing import Protocol

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.world.scene.contracts import Scene

AGENT = "opening_suggest"


class ModelCall(Protocol):
    async def __call__(self, request: ModelInput) -> CallOutput:
        """Caller-bound runtime model service."""
        ...


@dataclass(frozen=True, repr=False)
class Input:
    """Scenario-only opening hints: never receives character identities, moods, or history."""

    scene: Scene
    narrator_directives: str
    session_id: SessionId
    output_tokens: TokenCount


@dataclass(frozen=True, repr=False)
class OpeningCandidate:
    event: str
    conversation_hook: str


class OpeningsError(ValueError):
    """The accepted response did not carry three valid opening suggestion objects."""

    def __init__(self) -> None:
        super().__init__("Opening suggestions response lacks three valid suggestion entries")
