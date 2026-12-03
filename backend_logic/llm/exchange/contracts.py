import asyncio
from dataclasses import dataclass, field
from typing import Literal

from backend_logic.runtime.config.providers.contracts import TimeoutSeconds
from backend_logic.sessions.state.contracts import SessionId

from ..credentials.contracts import Credentials
from ..request.contracts import BoundRequest, ResponseContract
from ..response.extract.contracts import ExtractedResponse, ExtractionError, ExtractionResultError
from ..response.parse.contracts import ContentError
from ..response.parse.contracts import Output as AdmittedContent
from ..structured.admit.contracts import AdmissionResultError, RootShapeError
from ..structured.value.contracts import ValueResultError, ValueValidationError
from ..transport.contracts import (
    ByteCount,
    CapturedResponse,
    CaptureLimitError,
    CaptureResultError,
    StatusCode,
)
from ..transport.envelope.contracts import EnvelopeError, EnvelopeResultError

type GuardRetry = Literal[
    "", "physical_action", "whisper_leak", "repetition", "suggestion_output", "hint_omitted"
]


@dataclass(frozen=True, repr=False)
class Observation:
    session_id: SessionId
    turn_number: int
    agent: str
    # Monotone dispatch sequence belongs to the future logical call owner; do not
    # reuse a JSON-retry index after credential recovery or insert it into prompts.
    attempt: int
    guard_retry: GuardRetry
    operation_id: str | None


@dataclass(frozen=True, repr=False)
class Input:
    """Caller owns agency/privacy, coherent provider binding and stable client lease.

    Request preparation, effective output-budget checks, target authorization and
    pre-dispatch evidence must have completed. Credentials belong to THIS bound target.
    Client base is bound to that target for relative endpoints. Transport/hooks do not
    retry or mutate the dispatch. Fresh requests ignore ambient headers/query/cookies
    without clearing client defaults; auth flow and redirects are disabled explicitly.
    Caller journals every success/failure/cancellation, sanitizing private recovery data
    centrally before persistence. This child neither grants authorization nor retries.
    Types and a manually constructed Input do not prove those preconditions.
    """

    observation: Observation
    request: BoundRequest
    response: ResponseContract
    credentials: Credentials
    timeout: TimeoutSeconds


type Phase = Literal[
    "prepare",
    "dispatch",
    "capture",
    "status",
    "envelope",
    "extract",
    "admit",
    "close",
    "materialize",
]


@dataclass(frozen=True)
class TransportFailure:
    kind: Literal["request", "timeout"]


@dataclass(frozen=True)
class NativeTimeoutFailure:
    """Builtin TimeoutError, not HTTPX RequestError; source does not retry this class."""

    phase: Phase


@dataclass(frozen=True)
class StatusFailure:
    status: StatusCode


@dataclass(frozen=True)
class InternalFailure:
    phase: Phase


type Failure = (
    TransportFailure
    | NativeTimeoutFailure
    | StatusFailure
    | InternalFailure
    | CaptureLimitError
    | CaptureResultError
    | EnvelopeError
    | EnvelopeResultError
    | ExtractionError
    | ExtractionResultError
    | ContentError
    | RootShapeError
    | AdmissionResultError
    | ValueValidationError
    | ValueResultError
)


@dataclass(frozen=True, repr=False)
class Recovery:
    observation: Observation
    phase: Phase
    dispatched: bool
    status: StatusCode | None
    received_bytes: ByteCount | None
    elapsed_seconds: float | None
    closed: bool
    close_failed: bool
    captured: CapturedResponse | None
    extracted: ExtractedResponse | None
    admitted: AdmittedContent | None
    failure: Failure | None
    classification: Literal["owner_private"] = field(default="owner_private", init=False)


@dataclass(frozen=True, repr=False)
class Output:
    captured: CapturedResponse
    extracted: ExtractedResponse
    admitted: AdmittedContent
    receipt: Recovery


class ExchangeError(RuntimeError):
    """Fixed outward diagnostic; recovery is PRIVATE, not an HTTP error DTO.

    No automatic retry. The future call owner classifies known generation failures;
    internal/terminal/close failures MUST NOT regenerate, even when another failure
    was captured first. A dispatch flag says send was entered, not remote execution.
    """

    def __init__(self, recovery: Recovery) -> None:
        super().__init__("LLM exchange failed")
        self.recovery = recovery


class ExchangeSetupError(ValueError):
    """Snapshot/clock failure before any dispatch; never export private callback text."""

    dispatched: Literal[False] = False

    def __init__(self) -> None:
        super().__init__("LLM exchange setup failed")


class ExchangeCancelled(asyncio.CancelledError):
    """Cancellation remains cancellation, with private effect/result recovery attached."""

    def __init__(self, recovery: Recovery) -> None:
        super().__init__("LLM exchange cancelled")
        self.recovery = recovery
