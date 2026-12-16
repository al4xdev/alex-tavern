from copy import deepcopy
from typing import Self

from backend_logic.storage.files import JsonValue

from ....request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    ClientRelativeEndpoint,
    JsonObject,
    JsonSchema,
    JsonSchemaEnvelope,
    PreparationError,
    PreparedRequest,
    RequestBody,
)
from ....request.messages.encode.run import run as encode_messages
from ...endpoint.contracts import Input as EndpointInput
from ...endpoint.contracts import Local
from ...endpoint.run import run as admit_endpoint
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
        """Require llama identity/positive non-bool budget/coherent schema doc presence.

        Detach messages; Text no format, JsonObject type=json_object; schema responses use
        the COMPLETE encoded native envelope. Do NOT invent strict/name/transform schema
        or add schema prose. Output reservation unchanged even with thinking override.
        Set adapted/messages/response_format/output_tokens without input mutation.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("llama adaptation requires input")
        if initial.target.provider != "llama_cpp":
            raise PreparationError("provider_mismatch")
        if (
            type(initial.output_tokens) is not int
            or initial.output_tokens <= 0
            or isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope))
            != (initial.schema_envelope is not None)
        ):
            raise PreparationError("preparation_failed")
        response_format: dict[str, JsonValue] | None = None
        if isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope)):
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
        self.container.messages = tuple(deepcopy(message) for message in initial.messages)
        self.container.response_format = response_format
        self.container.output_tokens = initial.output_tokens
        self.container.adapted = True
        return self

    def select_destination(self) -> Self:
        """Admit endpoint; nonempty base.rstrip('/')+'/chat/completions', empty→relative
        /v1/chat/completions. No invented host; runtime owns authorized relative base.
        """
        initial = self.container.input
        if initial is None or not self.container.adapted:
            raise RuntimeError("llama destination requires adapted semantics")
        admit_endpoint(EndpointInput(initial.target.api_base, Local()))
        self.container.destination = (
            AbsoluteEndpoint(initial.target.api_base.rstrip("/") + "/chat/completions")
            if initial.target.api_base
            else ClientRelativeEndpoint("/v1/chat/completions")
        )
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
            raise RuntimeError("llama body requires adapted semantics and endpoint")
        messages: list[JsonValue] = list(encode_messages(self.container.messages))
        body: dict[str, JsonValue] = {
            "model": initial.target.model,
            "messages": messages,
            "max_tokens": self.container.output_tokens,
            "stream": False,
            "cache_prompt": True,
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
            raise RuntimeError("llama preparation requires assembled body")
        return PreparedRequest(
            self.container.input.target,
            self.container.destination,
            self.container.body,
            self.container.messages,
            self.container.output_tokens,
            "json",
        )
