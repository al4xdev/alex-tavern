from dataclasses import dataclass, field
from typing import Literal, NewType, Protocol

from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.storage.files import JsonValue

from ..structured.schema.contracts import AdmittedSchema
from ..target.contracts import EffectiveTarget

SchemaName = NewType("SchemaName", str)
RequestBody = NewType("RequestBody", dict[str, JsonValue])


@dataclass(frozen=True)
class Message:
    # These are wire conversation roles, never a marker of human character ownership.
    role: Literal["system", "developer", "user", "assistant"]
    content: str = field(repr=False)


@dataclass(frozen=True, repr=False)
class RoleField:
    value: JsonValue


@dataclass(frozen=True, repr=False)
class ContentField:
    value: JsonValue


@dataclass(frozen=True, repr=False)
class ExtensionField:
    name: str
    value: JsonValue


type WireField = RoleField | ContentField | ExtensionField


@dataclass(frozen=True, repr=False)
class WireMessage:
    """Provider-specific external wire fields, not a canonical domain/context record.

    Known role/content keys have explicit variants; absence is no such field, not null.
    Field order preserves source JSON object insertion order. Extension names are dynamic,
    excluding role/content. Values remain opaque provider-owned JSON, NOT a claim of tool,
    vision or remote semantic support. Codec admission rejects duplicate/invalid fields.
    Privacy/agency and reference projection remain caller preconditions for both forms.
    """

    fields: tuple[WireField, ...]


type PromptMessage = Message | WireMessage
MessageDocument = NewType("MessageDocument", dict[str, JsonValue])


class MessageError(ValueError):
    def __init__(self) -> None:
        super().__init__("Invalid provider message data or instruction content")


@dataclass(frozen=True)
class Text:
    kind: Literal["text"] = field(default="text", init=False)


@dataclass(frozen=True)
class JsonObject:
    kind: Literal["json_object"] = field(default="json_object", init=False)


@dataclass(frozen=True)
class JsonSchema:
    name: SchemaName
    definition: AdmittedSchema = field(repr=False)
    kind: Literal["json_schema"] = field(default="json_schema", init=False)


@dataclass(frozen=True, repr=False)
class SchemaNameField:
    value: JsonValue


@dataclass(frozen=True)
class SchemaDefinitionSlot:
    """Placement of the sole admitted definition, not a second mutable schema value."""


@dataclass(frozen=True, repr=False)
class SchemaStrictField:
    value: JsonValue


@dataclass(frozen=True, repr=False)
class SchemaExtensionField:
    name: str
    value: JsonValue


type SchemaEnvelopeField = (
    SchemaNameField | SchemaDefinitionSlot | SchemaStrictField | SchemaExtensionField
)


@dataclass(frozen=True, repr=False)
class JsonSchemaEnvelope:
    """Provider envelope, not a canonical-domain JSON bag or remote capability promise.

    Exactly one definition slot; optional name/strict and extensions retain presence,
    arbitrary finite JSON values and order. Local validation uses only definition.
    The codec validates field coherence; this constructor alone is not that proof.
    """

    definition: AdmittedSchema
    fields: tuple[SchemaEnvelopeField, ...]
    kind: Literal["json_schema"] = field(default="json_schema", init=False)


type SchemaResponse = JsonSchema | JsonSchemaEnvelope
SchemaEnvelopeDocument = NewType("SchemaEnvelopeDocument", dict[str, JsonValue])
type ResponseContract = Text | JsonObject | SchemaResponse


@dataclass(frozen=True)
class AbsoluteEndpoint:
    url: str = field(repr=False)


@dataclass(frozen=True)
class ClientRelativeEndpoint:
    path: str = field(repr=False)


@dataclass(frozen=True)
class PreparedRequest:
    """Adapter candidate, not yet a coherence-checked or authorized dispatch.

    Body is external wire serialization, not a core domain state bag. Its owner must
    keep it stable. Semantic validation stays with the original ResponseContract even
    when an adapter implements schema requests using JSON Object mode plus instructions.
    Client-relative endpoints require an explicit suitable owner client at dispatch;
    preparation does not invent a base URL or assume the default runtime provides one.
    """

    target: EffectiveTarget
    destination: AbsoluteEndpoint | ClientRelativeEndpoint
    body: RequestBody = field(repr=False)
    effective_messages: tuple[PromptMessage, ...] = field(repr=False)
    output_tokens: TokenCount
    # HTTP envelope encoding, not the requested semantic response contract.
    envelope: Literal["json", "sse"]


BoundRequest = NewType("BoundRequest", PreparedRequest)


@dataclass(frozen=True)
class Fresh:
    target: EffectiveTarget
    messages: tuple[PromptMessage, ...] = field(repr=False)
    response: ResponseContract = field(repr=False)
    output_tokens: TokenCount
    language: str


@dataclass(frozen=True)
class Recorded:
    """Already-adapted recorded body, after any separately authorized replay edits.

    This constructor does not authenticate archive provenance or authorize replay.
    """

    target: EffectiveTarget
    request: PreparedRequest = field(repr=False)
    response: ResponseContract = field(repr=False)


type Input = Fresh | Recorded


@dataclass(frozen=True)
class AdapterInput:
    target: EffectiveTarget
    messages: tuple[PromptMessage, ...] = field(repr=False)
    response: ResponseContract = field(repr=False)
    # Complete wire envelope emitted from response, including its one encoded definition.
    schema_envelope: SchemaEnvelopeDocument | None = field(repr=False)
    output_tokens: TokenCount


@dataclass(frozen=True)
class Output:
    request: BoundRequest = field(repr=False)
    response: ResponseContract = field(repr=False)


class Adapter(Protocol):
    @property
    def name(self) -> ProviderId: ...

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        """Pure capability adaptation; no credentials, client, global config or network.

        Do not mutate/retain mutable caller data. Retain semantic constraints even if
        wire format changes; report effective messages, output budget and body mode.
        """
        ...

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        """Pure provider-owned body/metadata/endpoint-policy consistency check.

        Check effective target against body model/endpoint/thinking as applicable,
        mode, messages and effective budget; do not trust matching metadata alone.
        Reject ambiguity. Must not adapt/rewrite the body, resolve credentials, perform
        I/O or authorize a grant. This required port also applies to recorded requests.
        """
        ...


type ErrorCode = Literal["provider_mismatch", "preparation_failed", "inconsistent_request"]


class PreparationError(ValueError):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code
