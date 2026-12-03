import json
from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.storage.files import JsonValue

from .container import Container
from .contracts import AGENT, Input, ModelCall, OpeningCandidate, OpeningsError

_SYSTEM_PROMPT = (
    "Generate exactly three alternative opening-event hints for a roleplay scene.\n"
    "For each option, fill two short fields in the response language: `event` describes a "
    "concrete external occurrence that can happen now; `conversation_hook` says the event "
    "gives whichever people naturally notice it a reason to comment. The hook is only a "
    "compact clause of 6 to 12 words, with no examples or speculation.\n"
    "Keep the three occurrences materially different. Open only the immediate moment: "
    "do not outline a plot, resolve a conflict, choose a protagonist, or prescribe any "
    "character's decision, speech, feeling, goal, or physical action.\n"
    "Never name or describe a character and never emit a character ID. Refer only to "
    "'someone present' or 'those who notice'. Never require everyone to react and never "
    "choose who reacts. Keep actual comments unwritten, so Character agents remain free to "
    "create the conversation and a quiet observer may simply watch.\n"
    "Use only the scenario context supplied below. Return JSON only."
)

_USER_CONTRACT = (
    "\n\nFINAL OUTPUT CONTRACT (applies after every scenario directive above):\n"
    "For every item, `conversation_hook` must say that whoever naturally notices the "
    "event has a reason to comment on it. Make it a bare clause of 6 to 12 words: no "
    "possible topics, examples, explanations or speculation. Do not require everyone "
    "to react, do not select who reacts, and do not write the actual comments. Use no "
    "character name or ID; a quiet observer must remain free to only watch."
)

_SCHEMA_DEFINITION: JsonValue = {
    "type": "object",
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "event": {
                        "type": "string",
                        "minLength": 12,
                        "maxLength": 140,
                        "description": (
                            "One concise external event, one clause only, at most 140 characters."
                        ),
                    },
                    "conversation_hook": {
                        "type": "string",
                        "minLength": 20,
                        "maxLength": 120,
                        "description": (
                            "One bare 6-to-12-word clause saying whoever notices has reason to "
                            "comment; no examples, topics, or speculation."
                        ),
                    },
                },
                "required": ["event", "conversation_hook"],
                "additionalProperties": False,
            },
            "minItems": 3,
            "maxItems": 3,
        }
    },
    "required": ["suggestions"],
    "additionalProperties": False,
}


def _normalize_dashes(text: str) -> str:
    return (
        text.replace(" \u2014 ", ", ")
        .replace("\u2014", ", ")
        .replace(" \u2013 ", "-")
        .replace("\u2013", "-")
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def build_request(self) -> Self:
        """Require empty/input; build scenario-only messages and capped token budget."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Opening-suggestions request requires empty stage and input")
        scenario: dict[str, JsonValue] = {
            "location": initial.scene.location,
            "time_of_day": initial.scene.time_of_day,
            "physical_facts": dict(initial.scene.physical_facts),
            "world_directives": initial.narrator_directives.strip(),
        }
        user_content = (
            "SCENARIO CONTEXT:\n"
            + json.dumps(scenario, ensure_ascii=False, indent=2)
            + _USER_CONTRACT
        )
        self.container.request = ModelInput(
            Fresh(
                (Message("system", _SYSTEM_PROMPT), Message("user", user_content)),
                JsonSchema(
                    SchemaName("scenario_opening_suggestions"),
                    decode_schema(_SCHEMA_DEFINITION),
                ),
                TokenCount(min(int(initial.output_tokens), 512)),
            ),
            Observation(initial.session_id, 0, AGENT, "", None),
            2,
        )
        self.container.stage = "request"
        return self

    async def call_model(self, call: ModelCall) -> Self:
        """Require request; execute one logical model call."""
        if self.container.stage != "request" or self.container.request is None:
            raise RuntimeError("Opening-suggestions call requires a built request")
        self.container.output = await call(self.container.request)
        self.container.stage = "called"
        return self

    def read_suggestions(self) -> Self:
        """Require output; admit exactly three {event, conversation_hook} string pairs."""
        output = self.container.output
        if self.container.stage != "called" or output is None:
            raise RuntimeError("Opening-suggestions reading requires a model output")
        admitted = output.exchange.admitted
        if not isinstance(admitted, (ObjectOutput, ValueOutput)) or not isinstance(
            admitted.value, dict
        ):
            raise OpeningsError
        raw_items = admitted.value.get("suggestions")
        if not isinstance(raw_items, list) or len(raw_items) != 3:
            raise OpeningsError
        candidates: list[OpeningCandidate] = []
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                raise OpeningsError
            event = raw_item.get("event")
            hook = raw_item.get("conversation_hook")
            if not isinstance(event, str) or not isinstance(hook, str):
                raise OpeningsError
            candidates.append(OpeningCandidate(event, hook))
        self.container.candidates = candidates
        self.container.stage = "read"
        return self

    def format_openings(self) -> Self:
        """Require read; normalize dashes, strip trailing sentence punctuation, join with `; `."""
        if self.container.stage != "read" or self.container.candidates is None:
            raise RuntimeError("Opening-suggestions formatting requires read candidates")
        self.container.formatted = [
            f"{_normalize_dashes(item.event).strip().rstrip('. \u2026')}; "
            f"{_normalize_dashes(item.conversation_hook).strip().rstrip('. \u2026')}..."
            for item in self.container.candidates
        ]
        self.container.stage = "formatted"
        return self

    def materialize(self) -> list[str]:
        if self.container.stage != "formatted" or self.container.formatted is None:
            raise RuntimeError("Opening suggestions have not completed formatting")
        return self.container.formatted
