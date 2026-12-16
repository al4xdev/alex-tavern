from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ...state.contracts import SessionId


@dataclass(frozen=True, repr=False)
class ArchivedSource:
    """Trusted local exported evidence, not proof of origin or a new world turn.

    request is a version-1 journal line's "request" object (unadmitted JSON) and
    payload_sha256 the semantic hash of its "body". Source carried provider/model as
    separate keys; here they live inside request, so they cannot disagree with it.
    """

    session_id: str
    agent: str
    turn_number: int
    request: JsonValue
    payload_sha256: str


@dataclass(frozen=True, repr=False)
class Input:
    """Only declared replay factors (source ReplayCallRequest). Ranges checked by the pipe:

    agent 1..256 chars, turn_number None or >= 0, runs 1..5, max_tokens 0..131072
    (0 keeps the recorded budget), edit texts <= 65536 chars.
    """

    session_id: SessionId
    agent: str
    turn_number: int | None
    occurrence: int
    append_to_system: str = field(repr=False)
    replace_old: str = field(repr=False)
    replace_new: str = field(repr=False)
    runs: int
    max_tokens: int
    transport: Literal["http", "curl"]
    recorded_source: ArchivedSource | None


@dataclass(frozen=True, repr=False)
class Draw:
    chars: int
    content: str


@dataclass(frozen=True, repr=False)
class Output:
    """Experiment result for the owner; draws keep planned order, not completion order."""

    agent: str
    turn_number: int
    recorded_model: str
    active_model: str
    provider: str
    api_base: str
    transport: Literal["http", "curl"]
    source_payload_sha256: str
    source_session_id: str
    source_kind: Literal["log", "archive"]
    payload_sha256: str
    runs: tuple[Draw, ...]


class ReplayError(ValueError):
    """Fixed, secret-free experiment refusal/failure; provider diagnostics never included."""
