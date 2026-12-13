import json
from dataclasses import replace
from typing import Self

from backend_logic.extensions.model import Request
from backend_logic.extensions.model.call import run as calling_model

from backend_logic.plugins.contracts import PluginId
from backend_logic.sessions.turn.input.contracts import InputTexts
from backend_logic.storage.files import JsonValue

from .container import Container, Fields


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: InputTexts) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select(self) -> Self:
        """Speech, thought and action only: `event` is a scene event, not the character's
        own wording, and the Source plugin never corrected it."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Grammar selection requires the submitted texts")
        self.container.original = Fields(initial.speech, initial.thought, initial.action)
        return self

    def build_request(self) -> Self:
        """One request for the three fields; empty fields are sent (and must come back) empty.

        The prompt names no person behind the text: it is a character's own speech,
        thought and action, nothing else. The configured language is not added: the text
        keeps whatever language it was written in.
        """
        original = self.container.original
        if original is None:
            raise RuntimeError("Grammar request requires the selected fields")
        fields: dict[str, JsonValue] = {
            "speech": original.speech,
            "thought": original.thought,
            "action": original.action,
        }
        self.container.request = Request(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Correct only grammar, spelling, agreement, and punctuation in each "
                        "roleplay character field. Preserve its language, meaning, voice, "
                        "person, tense, facts, and intent. Do not embellish, summarize, "
                        "translate, or move content between fields. An empty field stays "
                        "empty. Return only the required JSON object."
                    ),
                },
                {"role": "user", "content": json.dumps(fields, ensure_ascii=False)},
            ],
            json_schema={
                "name": "grammar_cleanup",
                "schema": {
                    "type": "object",
                    "properties": {
                        "speech": {"type": "string"},
                        "thought": {"type": "string"},
                        "action": {"type": "string"},
                    },
                    "required": ["speech", "thought", "action"],
                    "additionalProperties": False,
                },
            },
            max_tokens=1024,
            use_configured_language=False,
        )
        return self

    async def ask(self) -> Self:
        request = self.container.request
        if request is None:
            raise RuntimeError("Grammar call requires a built request")
        self.container.answer = await calling_model.run(
            request, plugin_id=PluginId("dev.alex-tavern.grammar-tools")
        )
        self.container.answered = True
        return self

    def admit(self) -> Self:
        """Each field a string; an empty field stays empty, a non-empty one stays non-empty.

        The core input resolution checks the same emptiness rule after every wrapper; it is
        checked here too so the failure names this plugin's field.
        """
        original, answer = self.container.original, self.container.answer
        if original is None or not self.container.answered:
            raise RuntimeError("Grammar admission requires the model answer")
        if not isinstance(answer, dict):
            raise TypeError("Grammar result must be a JSON object")
        corrected: dict[str, str] = {}
        for name, before in (
            ("speech", original.speech),
            ("thought", original.thought),
            ("action", original.action),
        ):
            value = answer.get(name)
            if not isinstance(value, str):
                raise TypeError(f"Grammar result {name} must be a string")
            if not before.strip() and value.strip():
                raise ValueError(f"Grammar result populated empty field {name}")
            if before.strip() and not value.strip():
                raise ValueError(f"Grammar result erased non-empty field {name}")
            # A blank field is returned exactly as submitted, whitespace included.
            corrected[name] = value if before.strip() else before
        self.container.corrected = Fields(
            corrected["speech"], corrected["thought"], corrected["action"]
        )
        return self

    def materialize(self) -> InputTexts:
        initial, corrected = self.container.input, self.container.corrected
        if initial is None or corrected is None:
            raise RuntimeError("Grammar correction has not been admitted")
        return replace(
            initial, speech=corrected.speech, thought=corrected.thought, action=corrected.action
        )
