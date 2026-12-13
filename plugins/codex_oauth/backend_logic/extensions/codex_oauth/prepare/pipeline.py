from copy import deepcopy
from typing import Self

from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    JsonObject,
    JsonSchema,
    JsonSchemaEnvelope,
    Message,
    PreparationError,
    PreparedRequest,
    PromptMessage,
    RequestBody,
    RoleField,
    WireMessage,
)
from backend_logic.llm.request.messages.encode.run import run as encode_messages
from backend_logic.storage.files import JsonValue

from ..contracts import BASE_URL
from .container import Container


def as_developer(message: PromptMessage) -> PromptMessage:
    """Responses instructions travel as `developer`; every other role and field is kept."""
    if isinstance(message, Message):
        return Message("developer", message.content) if message.role == "system" else message
    return WireMessage(
        tuple(
            RoleField("developer")
            if isinstance(item, RoleField) and item.value == "system"
            else item
            for item in message.fields
        )
    )


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: AdapterInput) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def adapt_semantics(self) -> Self:
        """Source adaptation: no reasoning, a chosen model, strict schema format, no cap.

        This documented plan-usage route does not accept `max_output_tokens`: the requested
        budget is kept as the prepared request's evidence, never misrepresented on the wire.
        System messages become developer messages (the effective messages report that).
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("ChatGPT adaptation requires input")
        if initial.target.provider != "codex_oauth":
            raise PreparationError("provider_mismatch")
        schema = isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope))
        if (
            initial.target.thinking_enabled
            or not initial.target.model
            or type(initial.output_tokens) is not int
            or initial.output_tokens <= 0
            or schema != (initial.schema_envelope is not None)
        ):
            raise PreparationError("preparation_failed")
        text_format: dict[str, JsonValue] | None = None
        if initial.schema_envelope is not None:
            name = initial.schema_envelope.get("name")
            definition = initial.schema_envelope.get("schema")
            if not isinstance(name, str) or not isinstance(definition, dict):
                raise PreparationError("preparation_failed")
            text_format = {
                "type": "json_schema",
                "name": name,
                "schema": deepcopy(definition),
                "strict": True,
            }
        elif isinstance(initial.response, JsonObject):
            text_format = {"type": "json_object"}
        self.container.messages = tuple(as_developer(message) for message in initial.messages)
        self.container.text_format = text_format
        self.container.requested_tokens = initial.output_tokens
        self.container.adapted = True
        return self

    def assemble(self) -> Self:
        initial = self.container.input
        if initial is None or self.container.messages is None or not self.container.adapted:
            raise RuntimeError("ChatGPT body requires adapted semantics")
        messages: list[JsonValue] = list(encode_messages(self.container.messages))
        body: dict[str, JsonValue] = {
            "model": initial.target.model,
            "input": messages,
            "store": False,
            "stream": True,
        }
        if self.container.text_format is not None:
            body["text"] = {"format": self.container.text_format}
        self.container.body = RequestBody(body)
        return self

    def materialize(self) -> PreparedRequest:
        if (
            self.container.input is None
            or self.container.body is None
            or self.container.messages is None
            or self.container.requested_tokens is None
        ):
            raise RuntimeError("ChatGPT preparation requires an assembled body")
        return PreparedRequest(
            self.container.input.target,
            AbsoluteEndpoint(f"{BASE_URL}/responses"),
            self.container.body,
            self.container.messages,
            self.container.requested_tokens,
            "sse",
        )
