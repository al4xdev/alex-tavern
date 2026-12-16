from typing import Self

from backend_logic.llm.call.contracts import Fresh, Observation
from backend_logic.llm.request.contracts import JsonSchema, Message, SchemaName
from backend_logic.llm.structured.admit.contracts import ObjectOutput, ValueOutput
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.roles.historian.prompt.run import run as render_prompt
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.storage.files import JsonValue

from .container import Container
from .contracts import AGENT, Completed, Input, ModelCall, SummaryError


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def build_request(self) -> Self:
        """Require empty/input; store system+user messages and the story_summary contract."""
        initial = self.container.input
        if self.container.stage != "empty" or initial is None:
            raise RuntimeError("Historian request requires empty stage and input")
        prompt = render_prompt(initial.prompt)
        self.container.public_events = prompt.public_events
        definition: JsonValue = {
            "type": "object",
            "properties": {"story_summary": {"type": "string"}},
            "required": ["story_summary"],
            "additionalProperties": False,
        }
        self.container.request = ModelInput(
            # language None: the detached application language, like the Source config.
            Fresh(
                (Message("system", prompt.system), Message("user", prompt.user)),
                JsonSchema(SchemaName("summarizer_output"), decode_schema(definition)),
                initial.output_tokens,
            ),
            Observation(initial.session_id, initial.turn_number, AGENT, "", None),
            # Source call_agent allows three attempts in total.
            2,
        )
        self.container.stage = "request"
        return self

    def keep_summary(self) -> Self:
        """Require request with no public event; the current summary survives unchanged.

        Selection drops thoughts and every audience-limited record, so an eviction can
        leave nothing public. Asking the model to fold zero events would only invite it
        to rewrite the summary from nothing; no call, no completion notice.
        """
        initial = self.container.input
        if self.container.stage != "request" or initial is None:
            raise RuntimeError("Keeping the Historian summary requires a built request")
        if self.container.public_events != 0:
            raise RuntimeError("Keeping the Historian summary requires zero public events")
        self.container.summary = initial.prompt.story_summary
        self.container.stage = "unchanged"
        return self

    async def call_model(self, call: ModelCall) -> Self:
        """Require request; one logical model call, whose failure propagates unchanged."""
        if self.container.stage != "request" or self.container.request is None:
            raise RuntimeError("Historian call requires a built request")
        self.container.output = await call(self.container.request)
        self.container.stage = "called"
        return self

    def read_summary(self) -> Self:
        """Require output; store story_summary, rejecting any non-string (no coercion)."""
        output = self.container.output
        if self.container.stage != "called" or output is None:
            raise RuntimeError("Historian reading requires a model output")
        admitted = output.exchange.admitted
        if not isinstance(admitted, (ObjectOutput, ValueOutput)) or not isinstance(
            admitted.value, dict
        ):
            raise SummaryError
        summary = admitted.value.get("story_summary")
        if not isinstance(summary, str):
            raise SummaryError
        self.container.summary = summary
        self.container.stage = "read"
        return self

    def normalize_dashes(self) -> Self:
        """Require read; Source `normalize_generated_text`, applied to the summary only."""
        if self.container.stage != "read" or self.container.summary is None:
            raise RuntimeError("Historian normalization requires a read summary")
        self.container.summary = (
            self.container.summary.replace(" \u2014 ", ", ")
            .replace("\u2014", ", ")
            .replace(" \u2013 ", "-")
            .replace("\u2013", "-")
        )
        self.container.stage = "normalized"
        return self

    def notify_completed(self, completed: Completed | None) -> Self:
        """Require normalized; tell the caller once, after the response was accepted."""
        if self.container.stage != "normalized":
            raise RuntimeError("Historian notification requires a normalized summary")
        if completed is not None:
            completed(AGENT)
        self.container.stage = "notified"
        return self

    def materialize(self) -> str:
        if self.container.stage not in ("notified", "unchanged") or self.container.summary is None:
            raise RuntimeError("Historian summary has not completed")
        return self.container.summary
