import json
from typing import Self

from backend_logic.storage.files import JsonValue

from ....request.contracts import JsonObject, PromptMessage, Text
from ....request.messages.encode.run import run as encode_messages
from ...contracts import (
    RequestEvidence,
    ResponseEvidence,
    SchemaEnvelopeEvidence,
    SchemaEvidence,
)
from ..contracts import JOURNAL_FORMAT_VERSION
from .container import Container
from .contracts import EncodedLine, Input


def _messages(messages: tuple[PromptMessage, ...]) -> list[JsonValue]:
    documents: list[JsonValue] = []
    documents.extend(encode_messages(messages))
    return documents


def _semantic(response: Text | JsonObject | SchemaEvidence | SchemaEnvelopeEvidence) -> JsonValue:
    # Distinct closed kinds: the schema envelope is NOT a second "json_schema" kind on disk,
    # because a reader must know which decoder (definition vs envelope) admits it again.
    if isinstance(response, Text):
        return {"kind": "text"}
    if isinstance(response, JsonObject):
        return {"kind": "json_object"}
    if isinstance(response, SchemaEvidence):
        return {"kind": "json_schema", "name": response.name, "definition": response.definition}
    return {"kind": "json_schema_envelope", "document": response.document}


def _request(request: RequestEvidence) -> JsonValue:
    return {
        "provider": request.provider,
        "model": request.model,
        "api_base": request.api_base,
        "thinking_enabled": request.thinking_enabled,
        "destination": request.destination,
        "destination_kind": request.destination_kind,
        # "messages" are the EFFECTIVE adapted messages (debug drawer reads request.messages).
        "messages": _messages(request.effective_messages),
        "body": request.body,
        "output_tokens": int(request.output_tokens),
        "envelope": request.envelope,
        "response": _semantic(request.response),
    }


def _response(response: ResponseEvidence | None) -> JsonValue:
    if response is None:
        return None
    return {
        "dispatched": response.dispatched,
        "status": response.status,
        "body": response.body,
        "body_omission": response.body_omission,
        "content": response.content,
        "admitted": response.admitted,
        "elapsed_seconds": response.elapsed_seconds,
        "closed": response.closed,
        "close_failed": response.close_failed,
        "failure_kind": response.failure_kind,
        "received_bytes": None if response.received_bytes is None else int(response.received_bytes),
        "failure_code": response.failure_code,
        "usage": response.usage,
        "cache_hit_tokens": (
            None if response.cache_hit_tokens is None else int(response.cache_hit_tokens)
        ),
        "cache_miss_tokens": (
            None if response.cache_miss_tokens is None else int(response.cache_miss_tokens)
        ),
    }


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def project(self) -> Self:
        """Map every SanitizedRecord field to the version-1 line; no redaction happens here.

        The record was already sanitized by evidence.prepare; re-sanitizing would need
        the secrets this layer must never receive. Envelope fields come first so the
        line stays queryable by session/turn/agent like the source journal.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Journal encoding requires input")
        record = initial.record
        observation = record.observation
        self.container.document = {
            "evidence_version": JOURNAL_FORMAT_VERSION,
            "kind": "llm_attempt",
            "ts": initial.recorded_at,
            "session_id": observation.session_id,
            "turn_number": observation.turn_number,
            "agent": observation.agent,
            "attempt": observation.attempt,
            "guard_retry": observation.guard_retry,
            "operation_id": observation.operation_id,
            "phase": record.phase,
            "scope": record.scope,
            "classification": record.classification,
            "submitted_messages": (
                None if record.submitted_messages is None else _messages(record.submitted_messages)
            ),
            "request": _request(record.request),
            "input_estimate": {
                "characters": int(record.input_estimate.characters),
                "tokens": int(record.input_estimate.tokens),
                "basis": record.input_estimate.basis,
            },
            "response": _response(record.response),
        }
        return self

    def serialize(self) -> Self:
        """Compact UTF-8 JSON; nonfinite numbers fail instead of writing invalid JSON."""
        document = self.container.document
        if document is None:
            raise RuntimeError("Journal serialization requires a projected document")
        text = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # json.dumps escapes control characters, so the only newline is the terminator.
        self.container.line = EncodedLine((text + "\n").encode("utf-8"))
        return self

    def materialize(self) -> EncodedLine:
        if self.container.line is None:
            raise RuntimeError("Journal line has not been serialized")
        return self.container.line
