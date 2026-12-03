from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.application.contracts import ThresholdPercent
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.state.contracts import SessionId

from ...prepare.contracts import Report, SkipStatus
from ...prepare.preparation.contracts import Prepared
from ..assess.contracts import Disabled


@dataclass(frozen=True)
class Input:
    """Admitted automatic-compaction policy for one turn; the caller holds the session lock.

    `context_max` is None when the configured budget is not an integer: the Source then
    silently skips the gate (runner.py 1601-1605), exactly like `enabled=False`.
    """

    session_id: SessionId
    turn_number: int
    enabled: bool
    context_max: TokenCount | None
    output_tokens: TokenCount
    threshold_percent: ThresholdPercent
    undo_depth: int


@dataclass(frozen=True)
class PrepareRequest:
    """Arguments of the Source `_prepare_compaction` call; the draft stays with the preparer."""

    turn_number: int
    estimated_context: EstimatedTokens
    threshold: TokenCount


# The whole Prepared, not only its state: the turn publishes the checkpoint and later
# completes with the `Compacted` result and the unit counts (runner.py 2842-2843).
type Preparation = Prepared | Report


class Preparer(Protocol):
    async def prepare(self, request: PrepareRequest) -> Preparation:
        """Prepare reversible compaction under the caller's lock (`automatic/preparer`).

        May raise; the gate reports the failure without echoing the exception message,
        which can carry the private world summary being built.
        """
        ...


@dataclass(frozen=True)
class Failure:
    """Only what is safe to keep: never the exception message."""

    error_type: str
    error_repr: str


@dataclass(frozen=True)
class StatusRecord:
    """Source `log_compaction_status` arguments for trigger automatic."""

    session_id: SessionId
    turn_number: int
    status: SkipStatus | Literal["failed"]
    estimated_context: EstimatedTokens
    threshold: TokenCount
    reason: str
    failure: Failure | None


class StatusLog(Protocol):
    def record(self, status: StatusRecord) -> None: ...


type Output = Disabled | Report | Prepared
