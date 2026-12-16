from dataclasses import dataclass
from typing import Protocol

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.runtime.config.providers.contracts import TokenCount, WordCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.history import HistoryRecord, InputHistory
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.perception.scope.contracts import ScopedEvent
from backend_logic.world.scene.contracts import Scene

AGENT = "prose"

PROSE_SYSTEM = (
    "You are the prose narrator of a roleplay story. You receive the CONFIRMED\n"
    "events of the current beat and render them as immersive reader-facing\n"
    "narration.\n"
    "\n"
    "RULES:\n"
    "- Narrate ONLY the confirmed events and the visible scene. Never invent\n"
    "  outcomes, arrivals, discoveries, or reactions that are not in the events.\n"
    "- Ground the prose in the senses: name the concrete physical details a\n"
    "  witness would perceive. Third person, present tense, vivid but economical.\n"
    "- Never state anyone's thoughts, intentions, or emotions as fact; describe\n"
    "  observable evidence only.\n"
    "- Never write dialogue lines for anyone. If an event says someone spoke,\n"
    "  reference the act of speaking without inventing or repeating the words\n"
    "  beyond what the event states.\n"
    "- Do not repeat a sentence from the transcript.\n"
    "- LEXICAL VARIATION IS MANDATORY. Each beat must use fresh vocabulary, a\n"
    "  new sentence opening, and a different sensory angle than any earlier\n"
    "  narration. Never reuse a distinctive noun-phrase or clause you already\n"
    "  wrote (if a prior beat said 'the fire almost out', do not write it again;\n"
    "  find another image or drop it). Reusing prior phrasing is a failure.\n"
    "- Never reference unspecified speech (no 'says something', 'exchanges\n"
    "  words'); dialogue renders separately. Never narrate anyone's silence,\n"
    "  hesitation to answer, or non-response — and never present someone's\n"
    "  stillness or not-moving as an event. Omit anyone the events give\n"
    "  nothing new to do.\n"
    "- Characters in zones that cannot perceive each other must NEVER be staged\n"
    "  as sharing space, hearing one another, or being 'a few meters' apart —\n"
    "  cut between separated spaces explicitly.\n"
    "- You are omniscient for identities: always name characters by their\n"
    "  canonical names and never describe anyone as unknown or unidentified.\n"
)

REPETITION_CORRECTION = (
    "CORRECTION: your previous draft repeated earlier narration nearly "
    "verbatim. Write this beat fresh: new sentence structures, new observed "
    "details, no reuse of prior phrasing."
)


class ModelCall(Protocol):
    async def __call__(self, request: ModelInput) -> CallOutput:
        """Caller-bound runtime model service."""
        ...


@dataclass(frozen=True, repr=False)
class Input:
    scene: Scene
    characters: dict[ActorId, Character]
    history: InputHistory
    events: tuple[ScopedEvent, ...]
    session_id: SessionId
    turn_number: int
    output_tokens: TokenCount
    context_max: TokenCount | None = None
    min_words: WordCount = WordCount(150)
    viewers: frozenset[ActorId] | None = None
    blocking: dict[ActorId, str] | None = None
    staging_viewers: frozenset[ActorId] | None = None


def visible_prose_history(
    history: InputHistory, viewers: frozenset[ActorId] | None
) -> list[HistoryRecord]:
    """The exact history records eligible for a prose reader group."""
    records: list[HistoryRecord] = []
    for item in history.inputs:
        for record in item.records:
            if not (
                record.content_type in ("narration", "speech")
                or (record.content_type == "action" and record.audience is None)
            ):
                continue
            if viewers is None or any(
                record.audience is None or viewer in record.audience or record.speaker == viewer
                for viewer in viewers
            ):
                records.append(record)
    return records


def visible_prose_events(
    events: tuple[ScopedEvent, ...], viewers: frozenset[ActorId] | None
) -> tuple[ScopedEvent, ...]:
    """Per-viewer event projection, shared with the clustering boundary."""
    if viewers is None:
        return events
    return tuple(
        event
        for event in events
        if any(v in event.witnesses or v == event.subject for v in viewers)
    )
