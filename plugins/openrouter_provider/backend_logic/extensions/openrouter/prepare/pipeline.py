from copy import deepcopy
from typing import Self

from backend_logic.llm.providers.endpoint.contracts import Cloud
from backend_logic.llm.providers.endpoint.contracts import Input as EndpointInput
from backend_logic.llm.providers.endpoint.run import run as admit_endpoint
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

from .container import Container
from .destination import completion_url


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: AdapterInput) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def adapt_semantics(self) -> Self:
        """Source pass-through: the requested response format goes on the wire unchanged.

        Text: no format. JsonObject: `{"type": "json_object"}`. Schema responses: the
        complete encoded native envelope under `json_schema` (source requested_format),
        with no schema prose added. The budget is the requested one. Never mutates input.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("OpenRouter adaptation requires input")
        if initial.target.provider != "openrouter":
            raise PreparationError("provider_mismatch")
        schema = isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope))
        if (
            type(initial.output_tokens) is not int
            or initial.output_tokens <= 0
            or schema != (initial.schema_envelope is not None)
        ):
            raise PreparationError("preparation_failed")
        response_format: dict[str, JsonValue] | None = None
        if schema:
            if initial.schema_envelope is None or not isinstance(
                initial.schema_envelope.get("schema"), dict
            ):
                raise PreparationError("preparation_failed")
            response_format = {
                "type": "json_schema",
                "json_schema": deepcopy(initial.schema_envelope),
            }
        elif isinstance(initial.response, JsonObject):
            response_format = {"type": "json_object"}
        self.container.messages = tuple(initial.messages)
        self.container.response_format = response_format
        self.container.output_tokens = initial.output_tokens
        self.container.adapted = True
        return self

    def select_destination(self) -> Self:
        initial = self.container.input
        if initial is None or not self.container.adapted:
            raise RuntimeError("OpenRouter destination requires adapted semantics")
        admit_endpoint(EndpointInput(initial.target.api_base, Cloud(("openrouter.ai",))))
        self.container.destination = AbsoluteEndpoint(completion_url(initial.target.api_base))
        return self

    def assemble(self) -> Self:
        initial = self.container.input
        if (
            initial is None
            or self.container.messages is None
            or self.container.output_tokens is None
            or not self.container.adapted
            or self.container.destination is None
        ):
            raise RuntimeError("OpenRouter body requires adapted semantics and endpoint")
        messages: list[JsonValue] = list(encode_messages(self.container.messages))
        body: dict[str, JsonValue] = {
            "model": initial.target.model,
            "messages": messages,
            "max_tokens": self.container.output_tokens,
            "stream": False,
        }
        if self.container.response_format is not None:
            body["response_format"] = self.container.response_format
        self.container.body = RequestBody(body)
        return self

    def materialize(self) -> PreparedRequest:
        if (
            self.container.input is None
            or self.container.body is None
            or self.container.messages is None
            or self.container.output_tokens is None
            or self.container.destination is None
        ):
            raise RuntimeError("OpenRouter preparation requires assembled body")
        return PreparedRequest(
            self.container.input.target,
            self.container.destination,
            self.container.body,
            self.container.messages,
            self.container.output_tokens,
            "json",
        )
