from copy import deepcopy
from typing import Self

from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    JsonObject,
    JsonSchema,
    JsonSchemaEnvelope,
    PreparationError,
    PreparedRequest,
    RequestBody,
)
from backend_logic.llm.request.messages.encode.run import run as encode_messages
from backend_logic.storage.files import JsonValue

from ..contracts import BASE_URL
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: AdapterInput) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def adapt_semantics(self) -> Self:
        """Source Responses adaptation: no reasoning, a chosen model, strict schema format.

        Reasoning settings need account-specific calibration, so a thinking target is
        refused, as is an empty model (the resolver separately requires it in the live
        catalog). A schema response becomes `text.format` `json_schema` with the encoded
        name and schema and `strict: true`; JSON object mode becomes `json_object`; text
        adds no format. The requested budget is `max_output_tokens`. Never mutates input.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("SuperGrok adaptation requires input")
        if initial.target.provider != "grok_supergrok":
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
        self.container.messages = tuple(initial.messages)
        self.container.text_format = text_format
        self.container.output_tokens = initial.output_tokens
        self.container.adapted = True
        return self

    def assemble(self) -> Self:
        initial = self.container.input
        if (
            initial is None
            or self.container.messages is None
            or self.container.output_tokens is None
            or not self.container.adapted
        ):
            raise RuntimeError("SuperGrok body requires adapted semantics")
        messages: list[JsonValue] = list(encode_messages(self.container.messages))
        body: dict[str, JsonValue] = {
            "model": initial.target.model,
            "input": messages,
            "max_output_tokens": self.container.output_tokens,
            "stream": False,
            "store": False,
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
            or self.container.output_tokens is None
        ):
            raise RuntimeError("SuperGrok preparation requires an assembled body")
        return PreparedRequest(
            self.container.input.target,
            # Fixed route; the configured api_base is admitted only when it equals it.
            AbsoluteEndpoint(f"{BASE_URL}/responses"),
            self.container.body,
            self.container.messages,
            self.container.output_tokens,
            "json",
        )
