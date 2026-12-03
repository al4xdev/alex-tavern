import json
from dataclasses import dataclass
from typing import Literal, Self, TypeGuard
from urllib.parse import quote, quote_plus

from backend_logic.storage.files import JsonValue

from ...exchange.contracts import (
    Failure,
    NativeTimeoutFailure,
    StatusFailure,
    TransportFailure,
)
from ...request.contracts import (
    AbsoluteEndpoint,
    JsonObject,
    JsonSchema,
    JsonSchemaEnvelope,
    PromptMessage,
    Text,
)
from ...request.messages.decode.run import run as decode_messages
from ...request.messages.encode.run import run as encode_messages
from ...request.schema_envelope.encode.run import run as encode_schema_envelope
from ...response.extract.contracts import ExtractionError, UsageDocument
from ...response.parse.contracts import ContentError
from ...structured.admit.contracts import RootShapeError
from ...structured.schema.contracts import SchemaDocument
from ...structured.schema.encode import run as encoding_schema
from ...structured.value.contracts import ValueValidationError
from ...transport.contracts import CaptureLimitError
from ...transport.envelope.contracts import EnvelopeError
from ..contracts import (
    FailureCode,
    Input,
    ObservationEvidence,
    Record,
    RequestEvidence,
    ResponseEvidence,
    SanitizedRecord,
    SchemaEnvelopeEvidence,
    SchemaEvidence,
)
from .container import Container


def _array(value: object) -> TypeGuard[list[object]]:
    return type(value) is list


def _object(value: object) -> TypeGuard[dict[object, object]]:
    return type(value) is dict


def _embedded_json(value: object) -> TypeGuard[JsonValue]:
    """Only narrow json.loads' acyclic library output at embedded-text ingestion."""
    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if item is None or type(item) in (bool, int, float, str):
            continue
        if _array(item):
            pending.extend(item)
        elif _object(item):
            for key, child in item.items():
                if type(key) is not str:
                    return False
                pending.append(child)
        else:
            return False
    return True


def _decode_embedded(text: str) -> tuple[JsonValue, bool]:
    """Keep last-key semantics, but never restore discarded secret-bearing raw text.

    Duplicate-key canonicalization is an evidence-only difference: the model output
    and raw exchange remain unchanged. Unknown values live only in this JSON ingress.
    """
    duplicates = False

    def last_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        nonlocal duplicates
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                duplicates = True
            result[key] = value
        return result

    decoded: object = json.loads(text, object_pairs_hook=last_pairs)
    if not _embedded_json(decoded) or not isinstance(decoded, (dict, list)):
        raise RuntimeError("Evidence decoder returned an unsupported value")
    return decoded, duplicates


def _variants(secrets: tuple[str, ...]) -> tuple[str, ...]:
    values: set[str] = set()
    for secret in secrets:
        if secret:
            try:
                values.update(
                    (
                        secret,
                        quote(secret),
                        quote(secret, safe=""),
                        quote_plus(secret),
                        json.dumps(secret, ensure_ascii=False)[1:-1],
                        json.dumps(secret, ensure_ascii=True)[1:-1],
                    )
                )
            except ValueError, RecursionError:
                raise RuntimeError("Evidence secret encoding failed") from None

    def longest_first(value: str) -> tuple[int, str]:
        return -len(value), value

    return tuple(sorted(values, key=longest_first))


def _marker(variants: tuple[str, ...]) -> str:
    # The replacement itself must not repeat a known nonempty secret.
    return "" if any(value in "[REDACTED]" for value in variants) else "[REDACTED]"


def _literal(text: str, variants: tuple[str, ...]) -> str:
    marker = _marker(variants)
    for value in variants:
        text = text.replace(value, marker)
    return text


def _secret_key(key: str) -> bool:
    return key.lower().replace("-", "").replace("_", "") in (
        "apikey",
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "authorization",
        "clientsecret",
        "devicecode",
        "password",
        "token",
        "secret",
        "cookie",
        "setcookie",
    )


@dataclass(frozen=True, repr=False)
class _Visit:
    value: JsonValue


@dataclass(frozen=True, repr=False)
class _ArrayDone:
    source: list[JsonValue]


@dataclass(frozen=True, repr=False)
class _ObjectDone:
    source: dict[str, JsonValue]
    masked: bool


@dataclass(frozen=True, repr=False)
class _TextDone:
    original: str
    prefix: str
    duplicates: bool


@dataclass(frozen=True, repr=False)
class _Result:
    value: JsonValue
    changed: bool


def _take(results: list[_Result], count: int) -> list[_Result]:
    if not count:
        return []
    selected = results[-count:]
    del results[-count:]
    return selected


def _wire(value: JsonValue, variants: tuple[str, ...] | None) -> JsonValue:
    """Detach verified wire JSON, optionally sanitizing; never serialize domain records.

    None means snapshot only. A tuple enables key masking and embedded-JSON processing,
    even without known secrets. Active identities reject cycles, not repeated acyclic
    references. Work is iterative so nesting does not create another Python depth cap.
    """
    pending: list[_Visit | _ArrayDone | _ObjectDone | _TextDone] = [_Visit(value)]
    results: list[_Result] = []
    active: set[int] = set()
    marker = "[REDACTED]" if variants is None else _marker(variants)
    while pending:
        task = pending.pop()
        if isinstance(task, _ArrayDone):
            children = _take(results, len(task.source))
            results.append(
                _Result([child.value for child in children], any(c.changed for c in children))
            )
            active.remove(id(task.source))
        elif isinstance(task, _ObjectDone):
            children = _take(results, len(task.source) * 2)
            mapped: dict[str, JsonValue] = {}
            for index in range(0, len(children), 2):
                key = children[index].value
                if not isinstance(key, str):
                    raise RuntimeError("Evidence JSON key sanitization failed")
                mapped[key] = children[index + 1].value
            results.append(_Result(mapped, task.masked or any(c.changed for c in children)))
            active.remove(id(task.source))
        elif isinstance(task, _TextDone):
            embedded = results.pop()
            if variants is None:
                raise RuntimeError("Evidence text sanitization requires a policy")
            if embedded.changed or task.duplicates:
                try:
                    text = task.prefix + json.dumps(embedded.value, ensure_ascii=False)
                except ValueError, RecursionError:
                    raise RuntimeError("Evidence JSON serialization failed") from None
            else:
                text = task.original
            text = _literal(text, variants)
            results.append(_Result(text, text != task.original))
        else:
            item = task.value
            if isinstance(item, (dict, list)):
                identity = id(item)
                if identity in active:
                    raise RuntimeError("Evidence wire JSON must be acyclic")
                active.add(identity)
                if isinstance(item, list):
                    pending.append(_ArrayDone(item))
                    pending.extend(_Visit(child) for child in reversed(item))
                else:
                    masked = variants is not None and any(
                        _secret_key(key) and child != marker for key, child in item.items()
                    )
                    pending.append(_ObjectDone(item, masked))
                    for key, child in reversed(item.items()):
                        replacement = marker if variants is not None and _secret_key(key) else child
                        pending.append(_Visit(replacement))
                        pending.append(_Visit(key))
            elif isinstance(item, str) and variants is not None:
                prefix = "\ufeff" if item.startswith("\ufeff") else ""
                candidate = item[len(prefix) :]
                if candidate.lstrip().startswith(("{", "[")):
                    try:
                        decoded, duplicates = _decode_embedded(candidate)
                    except json.JSONDecodeError:
                        pass
                    except ValueError, RecursionError:
                        raise RuntimeError("Evidence embedded JSON decoding failed") from None
                    else:
                        pending.append(_TextDone(item, prefix, duplicates))
                        pending.append(_Visit(decoded))
                        continue
                text = _literal(item, variants)
                results.append(_Result(text, text != item))
            else:
                results.append(_Result(item, False))
    if len(results) != 1:
        raise RuntimeError("Evidence JSON traversal did not complete")
    return results[0].value


def _text(value: str, variants: tuple[str, ...]) -> str:
    result = _wire(value, variants)
    if not isinstance(result, str):
        raise RuntimeError("Evidence text sanitization returned a non-string")
    return result


def _body(value: dict[str, JsonValue], variants: tuple[str, ...] | None) -> dict[str, JsonValue]:
    result = _wire(value, variants)
    if not isinstance(result, dict):
        raise RuntimeError("Evidence wire snapshot returned a non-object")
    return result


def _messages(
    values: tuple[PromptMessage, ...], variants: tuple[str, ...] | None
) -> tuple[PromptMessage, ...]:
    # Wire fields are evidence, not a domain state bag; include opaque keys/values in redaction.
    documents: list[JsonValue] = [_body(document, variants) for document in encode_messages(values)]
    return decode_messages(documents)


def _failure_kind(
    failure: Failure | None,
) -> (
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
):
    if failure is None:
        return None
    if isinstance(failure, TransportFailure):
        return "transport"
    if isinstance(failure, NativeTimeoutFailure):
        return "native_timeout"
    if isinstance(failure, StatusFailure):
        return "status"
    if isinstance(failure, CaptureLimitError):
        return "capture"
    if isinstance(failure, EnvelopeError):
        return "envelope"
    if isinstance(failure, ExtractionError):
        return "internal" if failure.code == "internal" else "extraction"
    if isinstance(failure, (ContentError, RootShapeError)):
        return "content"
    if isinstance(failure, ValueValidationError):
        return "schema"
    # Closed remaining variants are internal/result failures, never their private text.
    return "internal"


def _failure_code(failure: Failure | None) -> FailureCode | None:
    if isinstance(failure, (EnvelopeError, ExtractionError, ContentError, ValueValidationError)):
        return failure.code
    return None


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def project(self) -> Self:
        """Project typed private attempt data, no persistence or secret disclosure.

        Keep submitted=None for Recorded, not a fabricated original prompt. Record
        target/destination/effective messages/wire body and effective token budget.
        Encode the admitted semantic schema separately from provider wire adaptation.
        Recovery absent means response=None. Otherwise retain known dispatched/status,
        byte count/elapsed/close flags; content/usage/cache only from confirmed extracted.
        admitted marks actual recovery.admitted presence. Do not promote error candidates.
        Captured JSON body uses strict UTF-8 (BOM preserved); invalid encoding omitted.
        SSE raw body always omitted as stream_fragments: arbitrary delta structure can
        reconstruct secrets not present in one frame. Keep selected content separately.
        Known failure variants map to closed failure_kind; result/internal errors are
        internal, never printable exception text. Deep-detach caller's mutable wire data.
        failure_code comes only from known closed code fields, never exception messages.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Evidence projection requires attempt input")
        request = initial.request
        target = request.target
        destination = request.destination
        semantic: Text | JsonObject | SchemaEvidence | SchemaEnvelopeEvidence
        if isinstance(initial.response, JsonSchema):
            semantic = SchemaEvidence(
                initial.response.name,
                SchemaDocument(_body(encoding_schema.run(initial.response.definition), None)),
            )
        elif isinstance(initial.response, JsonSchemaEnvelope):
            semantic = SchemaEnvelopeEvidence(_body(encode_schema_envelope(initial.response), None))
        elif isinstance(initial.response, Text):
            semantic = Text()
        else:
            semantic = JsonObject()
        response: ResponseEvidence | None = None
        recovery = initial.recovery
        if recovery is not None:
            extracted = recovery.extracted
            body: str | None = None
            omission: Literal["none", "not_captured", "stream_fragments", "non_utf8"]
            if recovery.captured is None:
                omission = "not_captured"
            elif request.envelope == "sse":
                omission = "stream_fragments"
            else:
                try:
                    body = recovery.captured.body.decode("utf-8", errors="strict")
                except UnicodeDecodeError:
                    omission = "non_utf8"
                else:
                    omission = "none"
            response = ResponseEvidence(
                recovery.dispatched,
                recovery.status,
                body,
                omission,
                extracted.content if extracted is not None else None,
                recovery.admitted is not None,
                recovery.elapsed_seconds,
                recovery.closed,
                recovery.close_failed,
                _failure_kind(recovery.failure),
                recovery.received_bytes,
                _failure_code(recovery.failure),
                None
                if extracted is None or extracted.usage is None
                else UsageDocument(_body(extracted.usage, None)),
                None if extracted is None else extracted.cache_hit_tokens,
                None if extracted is None else extracted.cache_miss_tokens,
            )
        observation = initial.observation
        self.container.record = Record(
            ObservationEvidence(
                observation.session_id,
                observation.turn_number,
                observation.agent,
                observation.attempt,
                observation.guard_retry,
                observation.operation_id,
            ),
            initial.phase,
            initial.scope,
            None
            if initial.submitted_messages is None
            else _messages(initial.submitted_messages, None),
            RequestEvidence(
                target.provider,
                target.model,
                target.api_base,
                target.thinking_enabled,
                destination.url if isinstance(destination, AbsoluteEndpoint) else destination.path,
                "absolute" if isinstance(destination, AbsoluteEndpoint) else "client_relative",
                _messages(request.effective_messages, None),
                _body(request.body, None),
                request.output_tokens,
                request.envelope,
                semantic,
            ),
            initial.input_estimate,
            response,
        )
        return self

    def sanitize(self) -> Self:
        """Sanitize free text and wire JSON; preserve closed enums/codes and numbers.

        Replace nonempty known secrets longest-first including URL quote/quote_plus and
        JSON-escaped variants. Secret-named wire keys (case/-/_ normalized apiKey,
        accessToken,refreshToken,idToken,authorization,clientSecret,deviceCode,password,
        token,secret,cookie,setCookie) have values redacted. Keys/text values also pass
        literal redaction. Embedded JSON object/array strings need recursive key/value
        sanitization; reserialize when changed or duplicate keys discarded raw evidence.
        Canonicalization is evidence-only; raw exchange and Role outputs never change.
        An empty replacement avoids known secrets inside the usual redaction marker.
        Unknown json.loads output is
        contained ONLY at that actual embedded-JSON ingestion, no Any/cast/ignore.
        No domain-to-JSON/asdict bag, repr(exc), role normalization, I/O or mutation of
        input. This remains private evidence; redaction does not make thoughts public.
        """
        initial = self.container.input
        record = self.container.record
        if initial is None or record is None:
            raise RuntimeError("Evidence sanitization requires a projected attempt")
        variants = _variants(initial.sensitive_values)
        observation = record.observation
        request = record.request
        response = record.response
        semantic = request.response
        if isinstance(semantic, SchemaEvidence):
            semantic = SchemaEvidence(
                _text(semantic.name, variants),
                SchemaDocument(_body(semantic.definition, variants)),
            )
        elif isinstance(semantic, SchemaEnvelopeEvidence):
            semantic = SchemaEnvelopeEvidence(_body(semantic.document, variants))
        sanitized_response: ResponseEvidence | None = None
        if response is not None:
            sanitized_response = ResponseEvidence(
                response.dispatched,
                response.status,
                None if response.body is None else _text(response.body, variants),
                response.body_omission,
                None if response.content is None else _text(response.content, variants),
                response.admitted,
                response.elapsed_seconds,
                response.closed,
                response.close_failed,
                response.failure_kind,
                response.received_bytes,
                response.failure_code,
                None if response.usage is None else UsageDocument(_body(response.usage, variants)),
                response.cache_hit_tokens,
                response.cache_miss_tokens,
            )
        self.container.sanitized = SanitizedRecord(
            Record(
                ObservationEvidence(
                    _text(observation.session_id, variants),
                    observation.turn_number,
                    _text(observation.agent, variants),
                    observation.attempt,
                    _text(observation.guard_retry, variants),
                    None
                    if observation.operation_id is None
                    else _text(observation.operation_id, variants),
                ),
                record.phase,
                record.scope,
                None
                if record.submitted_messages is None
                else _messages(record.submitted_messages, variants),
                RequestEvidence(
                    _text(request.provider, variants),
                    _text(request.model, variants),
                    _text(request.api_base, variants),
                    request.thinking_enabled,
                    _text(request.destination, variants),
                    request.destination_kind,
                    _messages(request.effective_messages, variants),
                    _body(request.body, variants),
                    request.output_tokens,
                    request.envelope,
                    semantic,
                ),
                record.input_estimate,
                sanitized_response,
            )
        )
        return self

    def materialize(self) -> SanitizedRecord:
        if self.container.sanitized is None:
            raise RuntimeError("Evidence has not been sanitized")
        return self.container.sanitized
