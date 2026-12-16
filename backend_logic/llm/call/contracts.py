import asyncio
from dataclasses import dataclass
from typing import Literal

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId

from ..evidence.contracts import Phase, SanitizedRecord, Scope
from ..exchange.contracts import GuardRetry
from ..exchange.contracts import Output as ExchangeOutput
from ..exchange.contracts import Recovery as AttemptRecovery
from ..request.contracts import PreparedRequest, PromptMessage, ResponseContract
from ..target.contracts import Input as TargetInput


@dataclass(frozen=True, repr=False)
class Observation:
    session_id: SessionId
    turn_number: int
    agent: str
    guard_retry: GuardRetry
    operation_id: str | None


@dataclass(frozen=True, repr=False)
class Fresh:
    messages: tuple[PromptMessage, ...]
    response: ResponseContract
    output_tokens: TokenCount
    # None chooses the detached application language; empty deliberately disables it.
    language: str | None = None


@dataclass(frozen=True, repr=False)
class Recorded:
    request: PreparedRequest
    response: ResponseContract


@dataclass(frozen=True, repr=False)
class Input:
    """Caller has admitted configuration and constructed agency/privacy-scoped messages.

    Runtime owns a stable coherent provider binding and client lease; relative client
    base is authorized for the effective target. Generation ignores ambient client
    headers/query/cookies; transports/hooks must not introduce retries or mutation.
    Session operation lock is held by its owning caller.
    This call does not read/control a session, project a viewer, or admit a role intent.
    Output/recovery remain private until the role/domain owner accepts selected fields.
    """

    target: TargetInput
    request: Fresh | Recorded
    observation: Observation
    # Role JSON typically requests2; recorded replay requests0. No universal default.
    retries: int


@dataclass(frozen=True)
class AuthorizationReceipt:
    attempt: int
    outcome: Literal["entered", "granted", "rejected", "failed", "cancelled"]
    replacing_rejected: bool


@dataclass(frozen=True, repr=False)
class Recovery:
    observation: Observation
    scope: Scope
    attempt_count: int
    refresh_used: bool
    authorizations: tuple[AuthorizationReceipt, ...]
    attempts: tuple[AttemptRecovery, ...]
    result: ExchangeOutput | None
    pending_evidence_phase: Phase | None
    pending_evidence: SanitizedRecord | None


@dataclass(frozen=True, repr=False)
class Output:
    exchange: ExchangeOutput
    recovery: Recovery


class CallSetupError(ValueError):
    dispatched: Literal[False] = False

    def __init__(self) -> None:
        super().__init__("LLM call snapshot failed")


class CallError(RuntimeError):
    def __init__(self, recovery: Recovery) -> None:
        super().__init__("LLM call failed")
        self.recovery = recovery


class EvidenceError(RuntimeError):
    def __init__(self, recovery: Recovery) -> None:
        super().__init__("LLM evidence failed")
        self.recovery = recovery


class CallCancelled(asyncio.CancelledError):
    def __init__(self, recovery: Recovery) -> None:
        super().__init__("LLM call cancelled")
        self.recovery = recovery
