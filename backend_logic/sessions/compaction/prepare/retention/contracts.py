from dataclasses import dataclass

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.application.contracts import RecentTurnCount
from backend_logic.runtime.config.providers.contracts import TokenCount

from ....state.history import InputHistory
from ...history.partition.contracts import Partition
from ..contracts import SkipStatus, Trigger


@dataclass(frozen=True)
class Pressure:
    """The gate's measurement. Absent for manual runs and for automatic runs without one.

    Source reads the two numbers independently; the gate always passes both, so a
    half-known pair is not representable here.
    """

    estimated_context: EstimatedTokens
    threshold: TokenCount


@dataclass(frozen=True, repr=False)
class Input:
    history: InputHistory
    trigger: Trigger
    keep_recent: RecentTurnCount
    pressure: Pressure | None


@dataclass(frozen=True)
class Skipped:
    """Nothing is evicted. Automatic runs with a measurement report the retention block."""

    status: SkipStatus
    reason: str


@dataclass(frozen=True, repr=False)
class Retained:
    """`keep_recent` is the effective window, after any adaptive shrink."""

    keep_recent: int
    adapted: bool
    partition: Partition


type Output = Skipped | Retained
