from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.storage.files import JsonValue

from .container import Container, Stage
from .contracts import AGENT, SCHEMA_NAME, Input, Output

DELTA_CATEGORIES: tuple[str, ...] = (
    "decision_taken",
    "information_revealed",
    "position_or_access_changed",
    "attempt_got_consequence",
    "relationship_changed",
    "threat_advanced",
    "possibility_opened_or_closed",
    "none",
)

_AUDITED_TYPES = ("speech", "action", "narration")

DELTA_AUDIT_SCHEMA: JsonValue = {
    "type": "object",
    "properties": {
        "categories": {
            "type": "array",
            "items": {"type": "string", "enum": list(DELTA_CATEGORIES)},
        },
        "evidence": {"type": "string"},
    },
    "required": ["categories", "evidence"],
    "additionalProperties": False,
}

_SYSTEM_PROMPT = (
    "You audit whether a roleplay scene MATERIALLY moved on its most recent\n"
    "turn. A scene can be full of talk, motion, and vivid description and\n"
    "still stand still. Return, as a json object, only the material deltas\n"
    "the TURN UNDER AUDIT introduces that are GENUINELY NEW relative to the\n"
    "prior context.\n"
    "THE NOVELTY GATE (apply first, to every candidate delta):\n"
    "- If the turn re-narrates, rephrases, or reacts to something ALREADY\n"
    "  established in the prior context, that is NOT a new delta. An event\n"
    "  described a second time in different words is `none`. Characters\n"
    "  confirming they are unhurt, walking to a spot, or restating an\n"
    "  existing situation is `none`.\n"
    "- Only count what changes the story's trajectory from this turn onward.\n"
    "Categories (each must pass the novelty gate AND matter to the stakes):\n"
    "- decision_taken: a character commits to a NEW course of action.\n"
    "- information_revealed: a fact new to someone present becomes known AND\n"
    "  it changes a decision, stake, or relationship. Merely SEEING or\n"
    "  DESCRIBING the scene (smoke clearing, debris, a mark on the floor) is\n"
    "  NOT information_revealed.\n"
    "- position_or_access_changed: someone gains or loses real access to a\n"
    "  place, person, or object. Walking to an assigned spot is NOT this.\n"
    "- attempt_got_consequence: an action lands a real result, success or\n"
    "  failure, that a later turn must reckon with (not merely attempted).\n"
    "- relationship_changed: trust, alliance, or standing between parties\n"
    "  shifts.\n"
    "- threat_advanced: a danger or deadline FIRST appears or moves closer.\n"
    "  Re-describing a danger already present is `none`.\n"
    "- possibility_opened_or_closed: a new option appears or an existing one\n"
    "  is foreclosed.\n"
    "- none: the turn restated, reacted, hesitated, moved into position, or\n"
    "  described without changing anything above.\n"
    "Rules:\n"
    "- Quote the concrete words that prove each delta in `evidence`, and say\n"
    "  why it is NEW; if the verdict is `none`, leave `evidence` empty.\n"
    "- Return `none` alone when nothing material and new changed; never pair\n"
    "  it with another category.\n"
)


def _speaker_label(state: SessionState, speaker: str) -> str:
    if speaker == "Narrator":
        return "Narrator"
    subject = state.control.controlled_character_id if speaker == "Player" else speaker
    for actor_id, character in state.characters.items():
        if actor_id == subject:
            return character.mind.name
    return subject


def build_delta_audit_messages(state: SessionState) -> tuple[Message, ...]:
    audited: list[tuple[int, HistoryRecord]] = [
        (item.turn_number, rec)
        for item in state.history.inputs
        for rec in item.records
        if rec.content_type in _AUDITED_TYPES
    ]
    latest_turn = audited[-1][0] if audited else 0
    context = [(turn, rec) for turn, rec in audited if turn < latest_turn][-9:]
    under_audit = [(turn, rec) for turn, rec in audited if turn == latest_turn]
    audit_lines = [
        f"  {_speaker_label(state, rec.speaker)}: {rec.content[:240]}" for _, rec in under_audit
    ] or ["  (no turn yet)"]

    lines = [
        f"LOCATION: {state.scene.location} | TIME: {state.scene.time_of_day}",
        "PRIOR CONTEXT (oldest to newest, for grounding only):",
        *(f"  {_speaker_label(state, rec.speaker)}: {rec.content[:160]}" for _, rec in context),
        "",
        "TURN UNDER AUDIT (judge only this block):",
        *audit_lines,
    ]
    if state.story_summary:
        lines.insert(0, f"STORY SO FAR: {state.story_summary[:400]}")

    return (
        Message("system", _SYSTEM_PROMPT),
        Message("user", "\n".join(lines)),
    )


def _normalize_categories(raw: object) -> tuple[str, ...]:
    """Keep known categories in taxonomy order; drop `none` if paired."""
    if not isinstance(raw, list):
        return ()
    seen = {str(c) for c in raw}
    kept = tuple(c for c in DELTA_CATEGORIES if c in seen)
    material = tuple(c for c in kept if c != "none")
    return material or (("none",) if "none" in seen else ())


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Watcher-audit step requires stage {stage}")

    async def audit(self, *, call: ModelCall) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Watcher audit requires input")

        if not initial.enabled:
            self.container.categories = ()
            self.container.ran = False
            self.container.stage = "audited"
            return self

        state = initial.state
        messages = build_delta_audit_messages(state)
        schema = JsonSchema(
            SchemaName(SCHEMA_NAME),
            decode_schema(DELTA_AUDIT_SCHEMA),
        )
        call_output = await call(
            ModelInput(
                Fresh(messages, schema, TokenCount(256)),
                Observation(state.session_id, initial.turn_number, AGENT, "", None),
                2,
            )
        )
        admitted = call_output.exchange.admitted
        raw: dict[str, JsonValue] = (
            dict(admitted.value)
            if isinstance(admitted, (ObjectOutput, ValueOutput))
            and isinstance(admitted.value, dict)
            else {}
        )
        categories = _normalize_categories(raw.get("categories"))
        if bool(categories) and categories != ("none",):
            state.watcher.quiet_turns = 0
            state.watcher.silence_spent = False
        else:
            state.watcher.quiet_turns += 1

        self.container.categories = categories
        self.container.ran = True
        self.container.stage = "audited"
        return self

    def materialize(self) -> Output:
        self._require("audited")
        return Output(self.container.categories, self.container.ran)
