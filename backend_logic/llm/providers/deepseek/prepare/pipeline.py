import json
from typing import Self

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.storage.files import JsonValue

from ....request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    JsonObject,
    JsonSchema,
    JsonSchemaEnvelope,
    MessageDocument,
    PreparationError,
    PreparedRequest,
    RequestBody,
)
from ....request.messages.decode.run import run as decode_messages
from ....request.messages.encode.run import run as encode_messages
from ...endpoint.contracts import Cloud
from ...endpoint.contracts import Input as EndpointInput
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
        """Require DeepSeek, positive non-bool budget and coherent schema-document presence.

        Detach messages. Schema: compact ensure_ascii=False schema doc in exact source
        instruction, append to FIRST system via rstrip+'\n\n' or insert a system.
        Wire json_object fallback; no schema instruction for Text/JsonObject. Effective
        output=max(requested,8192) only when thinking. Set adapted/messages/format/budget.
        Never mutate input or replace local ResponseContract with the wire fallback.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("DeepSeek adaptation requires input")
        if initial.target.provider != "deepseek":
            raise PreparationError("provider_mismatch")
        if (
            type(initial.output_tokens) is not int
            or initial.output_tokens <= 0
            or type(initial.target.thinking_enabled) is not bool
            or isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope))
            != (initial.schema_envelope is not None)
        ):
            raise PreparationError("preparation_failed")
        messages = list(encode_messages(initial.messages))
        response_format: dict[str, JsonValue] | None = None
        if isinstance(initial.response, (JsonSchema, JsonSchemaEnvelope)):
            if initial.schema_envelope is None or not isinstance(
                initial.schema_envelope.get("schema"), dict
            ):
                raise PreparationError("preparation_failed")
            instruction = (
                "Return only one JSON object that conforms exactly to this JSON Schema. "
                "Do not add markdown or keys outside the schema:\n"
                + json.dumps(
                    initial.schema_envelope["schema"], ensure_ascii=False, separators=(",", ":")
                )
            )
            for message in messages:
                if message.get("role") == "system":
                    # Source schema adaptation stringifies; shared policy deliberately does not.
                    message["content"] = (
                        str(message.get("content", "")).rstrip() + "\n\n" + instruction
                    )
                    break
            else:
                messages.insert(0, MessageDocument({"role": "system", "content": instruction}))
            response_format = {"type": "json_object"}
        elif isinstance(initial.response, JsonObject):
            response_format = {"type": "json_object"}
        documents: list[JsonValue] = list(messages)
        self.container.messages = decode_messages(documents)
        self.container.response_format = response_format
        self.container.output_tokens = TokenCount(
            max(initial.output_tokens, 8192)
            if initial.target.thinking_enabled
            else initial.output_tokens
        )
        self.container.adapted = True
        return self

    def select_destination(self) -> Self:
        """Actual endpoint admission then api_base.rstrip('/')+'/chat/completions'."""
        initial = self.container.input
        if initial is None or not self.container.adapted:
            raise RuntimeError("DeepSeek destination requires adapted semantics")
        admit_endpoint(EndpointInput(initial.target.api_base, Cloud(("api.deepseek.com",))))
        self.container.destination = AbsoluteEndpoint(
            initial.target.api_base.rstrip("/") + "/chat/completions"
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
            raise RuntimeError("DeepSeek body requires adapted semantics and endpoint")
        messages: list[JsonValue] = list(encode_messages(self.container.messages))
        body: dict[str, JsonValue] = {
            "model": initial.target.model,
            "messages": messages,
            "max_tokens": self.container.output_tokens,
            "stream": False,
        }
        if self.container.response_format is not None:
            body["response_format"] = self.container.response_format
        body["thinking"] = {"type": "enabled" if initial.target.thinking_enabled else "disabled"}
        if initial.target.thinking_enabled:
            body["reasoning_effort"] = "low"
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
            raise RuntimeError("DeepSeek preparation requires assembled body")
        return PreparedRequest(
            self.container.input.target,
            self.container.destination,
            self.container.body,
            self.container.messages,
            self.container.output_tokens,
            "json",
        )
