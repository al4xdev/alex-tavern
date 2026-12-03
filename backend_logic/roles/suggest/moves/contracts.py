from dataclasses import dataclass

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.history import InputHistory
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.characters.disposition import Dispositions
from backend_logic.world.characters.perspective import Perspective
from backend_logic.world.scene.contracts import Scene

AGENT = "suggest_moves"
SCHEMA_NAME = "character_move_suggestions"

ALTERNATIVES_INSTRUCTION = """For this request, return THREE alternative next moves for yourself,
not one response and not a sequence of events. Each uses the normal speech,
thought and action_intent fields. None of these moves has happened.
Choose three materially different intentions that fit your personality and
what is happening NOW. They must not repeat the same question, warning or
promise in different words. Include a conversational option, a physical
attempt, and a reflective or observant option when appropriate to this scene.
A quiet option may have only thought; do not force speech into every option.
Your thought explains your immediate personal motivation, rather than reciting
your biography. Your action_intent never determines another person's action
or assumes success. Return the three options in the suggestions array.
"""


@dataclass(frozen=True, repr=False)
class SuggestedMove:
    speech: str
    thought: str
    action: str


@dataclass(frozen=True, repr=False)
class Input:
    """Blind to control ownership: target_id is just the acting character."""

    scene: Scene
    characters: dict[ActorId, Character]
    target_id: ActorId
    history: InputHistory
    output_tokens: TokenCount
    session_id: SessionId
    turn_number: int
    narrator_directives: str = ""
    context_max: TokenCount | None = None
    max_sentences: int = 3
    viewer_perspective: Perspective | None = None
    dispositions: Dispositions | None = None
