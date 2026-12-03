from dataclasses import dataclass, field
from typing import Literal

from backend_logic.runtime.providers.contracts import Provider

from ..credentials.contracts import Credentials
from ..estimate.contracts import PromptEstimate
from ..evidence.contracts import Phase, SanitizedRecord, Scope
from ..exchange.contracts import Output as ExchangeOutput
from ..exchange.contracts import Recovery
from ..request.contracts import Output as Prepared
from ..target.contracts import TargetConfiguration
from .contracts import AuthorizationReceipt, Input


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    configuration: TargetConfiguration | None = field(default=None, repr=False)
    provider: Provider | None = field(default=None, repr=False)
    prepared: Prepared | None = field(default=None, repr=False)
    input_estimate: PromptEstimate | None = None
    credentials: Credentials | None = field(default=None, repr=False)
    rejected: Credentials | None = field(default=None, repr=False)
    authorization_error: Literal["rejected", "failed"] | None = None
    sensitive_values: set[str] = field(default_factory=set, repr=False)
    attempt_count: int = 0
    refresh_used: bool = False
    authorizations: tuple[AuthorizationReceipt, ...] = ()
    attempts: tuple[Recovery, ...] = field(default=(), repr=False)
    last: Recovery | None = field(default=None, repr=False)
    result: ExchangeOutput | None = field(default=None, repr=False)
    scope: Scope = "prepare"
    evidence_scope: Scope | None = None
    pending_phase: Phase | None = None
    pending_evidence: SanitizedRecord | None = field(default=None, repr=False)
