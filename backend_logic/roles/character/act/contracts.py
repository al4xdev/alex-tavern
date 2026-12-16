from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.llm.request.contracts import Message
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.history import InputHistory
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.characters.disposition import Dispositions
from backend_logic.world.characters.perspective import Perspective
from backend_logic.world.scene.contracts import Scene

type WhisperGuardOutcome = Literal["retried", "redacted"]

PHYSICAL_ACTION_CORRECTION = (
    "\nCORRECTION: Your previous response was invalid. Physical actions and "
    "gestures belong ONLY in the action_intent field, stated as an attempt. "
    "speech carries audible dialogue; thought carries internal reaction.\n"
)
WHISPER_LEAK_CORRECTION = (
    "\nCORRECTION: Your previous speech exposed whispered confidential content "
    "aloud where people outside the whisper could hear it. Rephrase your speech "
    "without any detail from the whisper (no names, codes, numbers, or facts "
    "from it); your private thought may keep them.\n"
)
REPETITION_CORRECTION = (
    "\nCORRECTION: Your previous answer nearly repeated a line already in RECENT "
    "EVENTS (your own earlier words or another character's). Say something new: "
    "a fresh reaction or a next step, never a restatement of what was already "
    "said.\n"
)

CHARACTER_RESPONSE_SCHEMA_NAME = "character_response"
CHARACTER_RESPONSE_SCHEMA: JsonValue = {
    "type": "object",
    "properties": {
        "speech": {"type": ["string", "null"]},
        "thought": {"type": ["string", "null"]},
        "action_intent": {"type": ["string", "null"]},
    },
    "required": ["speech", "thought", "action_intent"],
    "additionalProperties": False,
}


class ModelCall(Protocol):
    async def __call__(self, request: ModelInput) -> CallOutput:
        """Caller-bound runtime model service."""
        ...


class WhisperGuardSink(Protocol):
    def __call__(
        self,
        session_id: SessionId,
        turn_number: int,
        character_id: ActorId,
        outcome: WhisperGuardOutcome,
        leaked_tokens: tuple[str, ...],
        attempt_number: int,
        /,
    ) -> None:
        """Record whisper_output_guard observation without coupling to disk."""
        ...


@dataclass(frozen=True, repr=False)
class CharacterOutput:
    speech: str | None
    thought: str | None
    action_intent: str | None


@dataclass(frozen=True, repr=False)
class PromptInput:
    """Shared prompt inputs for Character act and Move suggestions.

    Blind to control ownership: never carries controlled_id or Player ontology.
    Caller must already witness-filter and identity-project ``context``.
    """

    character: Character
    character_id: ActorId
    context: str
    history: InputHistory
    characters: dict[ActorId, Character]
    scene: Scene
    output_tokens: TokenCount
    context_max: TokenCount | None = None
    max_sentences: int = 3
    requested_audience: tuple[ActorId, ...] | None = None
    viewer_perspective: Perspective | None = None
    dispositions: Dispositions | None = None
    alignment_impulse: str = ""
    speech_intents: tuple[str, ...] = ()


@dataclass(frozen=True, repr=False)
class Input:
    prompt: PromptInput
    session_id: SessionId
    turn_number: int
    # Exposed audience for whisper-leak check when speech is whispered; None = public zone.
    whisper_exposed: frozenset[ActorId] | None = None


@dataclass(frozen=True, repr=False)
class BuiltPrompt:
    messages: tuple[Message, ...]
