from typing import Self

from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.storage.files import JsonValue

from ....request.contracts import (
    AbsoluteEndpoint,
    ClientRelativeEndpoint,
    JsonObject,
    JsonSchema,
    RequestBody,
    ResponseContract,
    SchemaName,
    Text,
)
from ....request.messages.decode.run import run as decode_messages
from ....request.schema_envelope.decode.run import run as decode_schema_envelope
from ....structured.schema.decode.run import run as decode_schema
from ....target.contracts import ApiBase, ModelName
from .container import Container
from .contracts import Input, RecordedRequest, RecordedRequestError


def _text(fields: dict[str, JsonValue], key: str) -> str:
    value = fields.get(key)
    if not isinstance(value, str):
        raise RecordedRequestError()
    return value


def _response(value: JsonValue) -> ResponseContract:
    if not isinstance(value, dict):
        raise RecordedRequestError()
    kind = value.get("kind")
    if kind == "text" and len(value) == 1:
        return Text()
    if kind == "json_object" and len(value) == 1:
        return JsonObject()
    if kind == "json_schema" and set(value) == {"kind", "name", "definition"}:
        name = value["name"]
        if not isinstance(name, str):
            raise RecordedRequestError()
        return JsonSchema(SchemaName(name), decode_schema(value["definition"]))
    if kind == "json_schema_envelope" and set(value) == {"kind", "document"}:
        return decode_schema_envelope(value["document"])
    raise RecordedRequestError()


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def admit_object(self) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Recorded request decoding requires input")
        document = initial.document
        expected = {
            "provider",
            "model",
            "api_base",
            "thinking_enabled",
            "destination",
            "destination_kind",
            "messages",
            "body",
            "output_tokens",
            "envelope",
            "response",
        }
        if not isinstance(document, dict) or set(document) != expected:
            raise RecordedRequestError()
        self.container.fields = document
        return self

    def decode(self) -> Self:
        """Any failure of a child codec is reported as one fixed RecordedRequestError."""
        fields = self.container.fields
        if fields is None:
            raise RuntimeError("Recorded request decoding requires an admitted object")
        thinking, body, tokens, envelope = (
            fields["thinking_enabled"],
            fields["body"],
            fields["output_tokens"],
            fields["envelope"],
        )
        if (
            not isinstance(thinking, bool)
            or not isinstance(body, dict)
            or isinstance(tokens, bool)
            or not isinstance(tokens, int)
            or envelope not in ("json", "sse")
        ):
            raise RecordedRequestError()
        destination = _text(fields, "destination")
        match fields["destination_kind"]:
            case "absolute":
                endpoint: AbsoluteEndpoint | ClientRelativeEndpoint = AbsoluteEndpoint(destination)
            case "client_relative":
                endpoint = ClientRelativeEndpoint(destination)
            case _:
                raise RecordedRequestError()
        try:
            messages = decode_messages(fields["messages"])
            response = _response(fields["response"])
        except RecordedRequestError:
            raise
        except Exception:
            raise RecordedRequestError() from None
        self.container.output = RecordedRequest(
            ProviderId(_text(fields, "provider")),
            ModelName(_text(fields, "model")),
            ApiBase(_text(fields, "api_base")),
            thinking,
            endpoint,
            messages,
            RequestBody(body),
            TokenCount(tokens),
            "json" if envelope == "json" else "sse",
            response,
        )
        return self

    def materialize(self) -> RecordedRequest:
        if self.container.output is None:
            raise RuntimeError("Recorded request has not been decoded")
        return self.container.output
