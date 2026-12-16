from dataclasses import dataclass, field
from typing import Literal, NewType, Protocol

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue

from ..estimate.contracts import PromptEstimate
from ..exchange.contracts import Observation, Recovery
from ..request.contracts import BoundRequest, JsonObject, PromptMessage, ResponseContract, Text
from ..response.extract.contracts import ErrorCode as ExtractionCode
from ..response.extract.contracts import UsageDocument
from ..structured.schema.contracts import SchemaDocument
from ..structured.value.contracts import ErrorCode as ValidationCode
from ..transport.contracts import ByteCount
from ..transport.envelope.contracts import ErrorCode as EnvelopeCode

type FailureCode = (
    ExtractionCode | ValidationCode | EnvelopeCode | Literal["json", "nonfinite", "depth"]
)

type Phase = Literal[
    "pre_credentials",
    "credentials_rejected",
    "credentials_failed",
    "pre_dispatch",
    "post_dispatch",
    "cancelled",
]
type Scope = Literal["prepare", "credentials", "exchange", "evidence", "backoff", "complete"]


@dataclass(frozen=True, repr=False)
class Input:
    observation: Observation
    phase: Phase
    scope: Scope
    submitted_messages: tuple[PromptMessage, ...] | None
    request: BoundRequest
    input_estimate: PromptEstimate
    recovery: Recovery | None
    sensitive_values: tuple[str, ...]
    response: ResponseContract


@dataclass(frozen=True, repr=False)
class ObservationEvidence:
    session_id: str
    turn_number: int
    agent: str
    attempt: int
    guard_retry: str
    operation_id: str | None


@dataclass(frozen=True, repr=False)
class SchemaEvidence:
    name: str
    definition: SchemaDocument
    kind: Literal["json_schema"] = field(default="json_schema", init=False)


@dataclass(frozen=True, repr=False)
class SchemaEnvelopeEvidence:
    # Sanitized external wire document: no longer proof of a valid schema/envelope.
    document: dict[str, JsonValue]
    kind: Literal["json_schema"] = field(default="json_schema", init=False)


@dataclass(frozen=True, repr=False)
class RequestEvidence:
    provider: str
    model: str
    api_base: str
    thinking_enabled: bool
    destination: str
    destination_kind: Literal["absolute", "client_relative"]
    effective_messages: tuple[PromptMessage, ...]
    body: dict[str, JsonValue]
    output_tokens: TokenCount
    envelope: Literal["json", "sse"]
    response: Text | JsonObject | SchemaEvidence | SchemaEnvelopeEvidence


@dataclass(frozen=True, repr=False)
class ResponseEvidence:
    dispatched: bool
    status: int | None
    body: str | None
    body_omission: Literal["none", "not_captured", "stream_fragments", "non_utf8"]
    content: str | None
    admitted: bool
    elapsed_seconds: float | None
    closed: bool
    close_failed: bool
    failure_kind: (
        Literal[
            "transport",
            "native_timeout",
            "status",
            "capture",
            "envelope",
            "extraction",
            "content",
            "schema",
            "internal",
        ]
        | None
    )

    received_bytes: ByteCount | None
    failure_code: FailureCode | None
    usage: UsageDocument | None
    cache_hit_tokens: TokenCount | None
    cache_miss_tokens: TokenCount | None


@dataclass(frozen=True, repr=False)
class Record:
    observation: ObservationEvidence
    phase: Phase
    scope: Scope
    submitted_messages: tuple[PromptMessage, ...] | None
    request: RequestEvidence
    input_estimate: PromptEstimate
    response: ResponseEvidence | None
    classification: Literal["owner_private"] = field(default="owner_private", init=False)


SanitizedRecord = NewType("SanitizedRecord", Record)


class Sink(Protocol):
    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        """Append privately; routing identity is not a redacted display field.

        Caller owns the operation/session lock; implementation owns append/read lock.
        No inference, callback retry, world mutation or claim that return implies fsync.
        This is a typed port, not an implemented persistent journal or access sandbox.
        """
        ...
