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
from .contracts import AGENT, SCHEMA_NAME, Input, Output, RecoveryRung

_PROGRESS_TYPES = ("speech", "action", "narration")

CAUSAL_INTERVENTION_SCHEMA: JsonValue = {
    "type": "object",
    "properties": {
        "source_thread": {"type": "string"},
        "target_state": {"type": "string"},
        "event_now": {"type": "string"},
        "expected_delta": {"type": "string"},
        "refractory_turns": {"type": "integer"},
    },
    "required": [
        "source_thread",
        "target_state",
        "event_now",
        "expected_delta",
        "refractory_turns",
    ],
    "additionalProperties": False,
}

_SYSTEM_PROMPT = (
    "The scene has stalled: nothing has materially changed for several\n"
    "turns and gentler recoveries are exhausted. Intervene, as a json\n"
    "object, with ONE external event that forces the story to move — but it\n"
    "must GROW from something already in play, never a shock from nowhere.\n"
    "Fill the causal contract:\n"
    "- source_thread: ONE open thread ALREADY present — a tension, an\n"
    "  unanswered question, an object in play, a pending action, an\n"
    "  approaching force. Quote its concrete evidence from the events above.\n"
    "- target_state: the state the scene should reach once this lands (what\n"
    "  the characters must now confront).\n"
    "- event_now: ONE short EXTERNAL event, one or two sentences in the\n"
    "  language of the scene, that escalates, answers, or complicates the\n"
    "  source_thread. It MUST be traceable to it; never introduce a figure,\n"
    "  object, sound, or force disconnected from it.\n"
    "- expected_delta: what materially changes because of the event.\n"
    "- refractory_turns: how many turns to let this land before intervening\n"
    "  again (2 to 4).\n"
    "Hard rule: the event is external to the characters' wills — never\n"
    "dictate any character's action, dialogue, thought, or decision, and\n"
    "never resolve an open mystery outright. Stay consistent with the\n"
    "location and physical facts.\n"
)


def _speaker_label(state: SessionState, speaker: str) -> str:
    if speaker == "Narrator":
        return "Narrator"
    subject = state.control.controlled_character_id if speaker == "Player" else speaker
    for actor_id, character in state.characters.items():
        if actor_id == subject:
            return character.mind.name
    return subject


def build_causal_intervention_messages(state: SessionState) -> tuple[Message, ...]:
    lines: list[str] = []
    if state.story_summary:
        lines.append(f"STORY SO FAR: {state.story_summary[:600]}")
    lines.extend(
        [
            f"LOCATION: {state.scene.location} | TIME: {state.scene.time_of_day}",
            f"PHYSICAL FACTS: {state.scene.physical_facts}",
            "RECENT EVENTS (oldest to newest):",
        ]
    )
    all_records: list[HistoryRecord] = [
        rec for item in state.history.inputs for rec in item.records
    ]
    recent = [rec for rec in all_records[-12:] if rec.content_type in _PROGRESS_TYPES]
    lines.extend(f"  {_speaker_label(state, rec.speaker)}: {rec.content[:160]}" for rec in recent)
    return (
        Message("system", _SYSTEM_PROMPT),
        Message("user", "\n".join(lines)),
    )


def _nonempty_str(raw: dict[str, JsonValue], key: str) -> str:
    value = raw.get(key)
    return value.strip() if isinstance(value, str) else ""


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
            raise RuntimeError(f"Watcher-recover step requires stage {stage}")

    def select_rung(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Watcher recover requires input")

        rung: RecoveryRung = "none"
        if initial.enabled:
            state = initial.state
            turns_since = state.narrative_tick - state.watcher.last_intervention_tick
            if (
                state.watcher.quiet_turns >= initial.quiet_threshold
                and turns_since >= initial.refractory_turns
            ):
                rung = "causal_disruption" if state.watcher.silence_spent else "allow_silence"

        self.container.rung = rung
        self.container.stage = "selected"
        return self

    async def maybe_intervene(self, *, call: ModelCall) -> Self:
        self._require("selected")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Watcher recover requires input")

        state = initial.state
        rung = self.container.rung
        event_now: str | None = None

        if rung == "allow_silence":
            state.watcher.silence_spent = True
        elif rung == "causal_disruption":
            messages = build_causal_intervention_messages(state)
            schema = JsonSchema(
                SchemaName(SCHEMA_NAME),
                decode_schema(CAUSAL_INTERVENTION_SCHEMA),
            )
            call_output = await call(
                ModelInput(
                    Fresh(messages, schema, TokenCount(384)),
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
            source_thread = _nonempty_str(raw, "source_thread")
            target_state = _nonempty_str(raw, "target_state")
            candidate_event = _nonempty_str(raw, "event_now")
            expected_delta = _nonempty_str(raw, "expected_delta")
            if source_thread and target_state and candidate_event and expected_delta:
                state.watcher.last_intervention_tick = state.narrative_tick
                state.watcher.quiet_turns = 0
                state.watcher.silence_spent = False
                event_now = candidate_event

        self.container.event_now = event_now
        self.container.stage = "recovered"
        return self

    def materialize(self) -> Output:
        self._require("recovered")
        return Output(self.container.rung, self.container.event_now)
