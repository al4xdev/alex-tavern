import random
from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.storage.files import JsonValue

from .container import Container, Stage
from .contracts import AGENT, SCHEMA_NAME, DriveDecision, Input, Output

_SYSTEM_PROMPT = (
    "You inject narrative momentum into a stalled roleplay scene.\n"
    "First identify ONE open thread ALREADY present in the recent events or\n"
    "story so far: a tension, an unanswered question, an object in play, a\n"
    "pending action, or an approaching force. Quote its concrete evidence in\n"
    "`source_thread`.\n"
    "Then propose ONE short EXTERNAL event that GROWS CAUSALLY from that\n"
    "thread and pushes the story forward. State in `expected_delta` what\n"
    "materially changes.\n"
    "Rules:\n"
    "- The event MUST be traceable to `source_thread`: it escalates, answers,\n"
    "  or complicates something already in the scene. Never introduce an\n"
    "  element disconnected from it (no figure, object, sound, or force from\n"
    "  nowhere).\n"
    "- One or two sentences, in the language of the scene.\n"
    "- The event must be external to the characters' wills: never dictate\n"
    "  any character's action, dialogue, thought, or decision.\n"
    "- Stay consistent with the location and physical facts; never contradict\n"
    "  them and never resolve an open mystery outright.\n"
)

_SEED_SCHEMA: JsonValue = {
    "type": "object",
    "properties": {
        "source_thread": {"type": "string"},
        "event": {"type": "string"},
        "expected_delta": {"type": "string"},
    },
    "required": ["source_thread", "event", "expected_delta"],
    "additionalProperties": False,
}


def _stalled_scene_lines(state: SessionState) -> list[str]:
    """Ref prompting.stalled_scene_context: summary, scene header, last 12 records.

    Every speaker is rendered by NAME (never by id, never as a control marker).
    """
    lines: list[str] = []
    if state.story_summary:
        lines.append(f"STORY SO FAR: {state.story_summary[:600]}")
    lines.append(f"LOCATION: {state.scene.location} | TIME: {state.scene.time_of_day}")
    lines.append(f"PHYSICAL FACTS: {state.scene.physical_facts}")
    lines.append("RECENT EVENTS (oldest to newest):")
    records = [record for item in state.history.inputs for record in item.records]
    for record in records[-12:]:
        if record.content_type not in ("speech", "action", "narration"):
            continue
        speaker = record.speaker
        character = None if speaker == "Narrator" else state.characters.get(speaker)
        label = character.mind.name if character is not None else str(speaker)
        lines.append(f"  {label}: {record.content[:160]}")
    return lines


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
            raise RuntimeError(f"Drive step requires stage {stage}")

    def evaluate(self) -> Self:
        """Deterministic hazard p = min(base + growth * quiet_turns, cap).

        The roll is seeded by (session id, next turn number after the recorded
        history), so replaying the same state reproduces the same decision.
        """
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Drive evaluation requires input")
        state, policy = initial.state, initial.policy
        quiet = state.turns_since_injected_event
        probability = min(
            policy.base_probability + policy.growth_per_quiet_turn * quiet,
            policy.max_probability,
        )
        last = next(
            (item.turn_number for item in reversed(state.history.inputs) if item.records), 0
        )
        roll = random.Random(f"{state.session_id}:{last + 1}").random()
        self.container.decision = DriveDecision(
            fired=policy.enabled and roll < probability,
            probability=round(probability, 4),
            quiet_turns=quiet,
            roll=round(roll, 4),
        )
        self.container.stage = "evaluated"
        return self

    async def seed(self, *, call: ModelCall) -> Self:
        self._require("evaluated")
        initial, decision = self.container.input, self.container.decision
        if initial is None or decision is None:
            raise RuntimeError("Drive seed requires an evaluated decision")
        if decision.fired:
            state = initial.state
            output = await call(
                ModelInput(
                    Fresh(
                        (
                            Message("system", _SYSTEM_PROMPT),
                            Message("user", "\n".join(_stalled_scene_lines(state))),
                        ),
                        JsonSchema(SchemaName(SCHEMA_NAME), decode_schema(_SEED_SCHEMA)),
                        TokenCount(256),
                    ),
                    Observation(state.session_id, initial.turn_number, AGENT, "", None),
                    2,
                )
            )
            admitted = output.exchange.admitted
            if (
                isinstance(admitted, (ObjectOutput, ValueOutput))
                and isinstance(admitted.value, dict)
                and isinstance(admitted.value.get("event"), str)
            ):
                event = admitted.value["event"]
                self.container.event_seed = event.strip() if isinstance(event, str) else ""
        self.container.stage = "seeded"
        return self

    def materialize(self) -> Output:
        self._require("seeded")
        decision = self.container.decision
        if decision is None:
            raise RuntimeError("Drive has not evaluated")
        return Output(decision, self.container.event_seed)
