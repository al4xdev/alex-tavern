from dataclasses import dataclass
from typing import Literal

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.providers.contracts import TokenCount

type Trigger = Literal["manual", "automatic"]
type SkipStatus = Literal["not_needed", "blocked_by_retention_window"]


@dataclass(frozen=True, repr=False)
class Report:
    """A non-compacted outcome (Source `_compaction_result`, runner.py 1696-1716).

    Manual runs carry no measurement, so both numbers are absent together; the Source
    reports `None` for them. Automatic runs from the gate always carry both.
    """

    status: SkipStatus | Literal["failed"]
    trigger: Trigger
    reason: str
    estimated_context: EstimatedTokens | None
    threshold: TokenCount | None
    context_max: TokenCount
    undo_depth: int


@dataclass(frozen=True, repr=False)
class Compacted:
    """The compacted outcome (Source `result`, runner.py 3513-3526).

    The Source also wrote constant `status`/`compacted`/`reason` keys; the type is the
    status here and the wire projection restores them. Record counts are `HistoryRecord`s
    inside the inputs, like the Source's flat record counts, not the input groups.
    """

    trigger: Trigger
    compaction_id: str
    cutoff_turn_number: int
    evicted_records: int
    kept_records: int
    estimated_context: EstimatedTokens | None
    threshold: TokenCount | None
    context_max: TokenCount
    undo_depth: int
