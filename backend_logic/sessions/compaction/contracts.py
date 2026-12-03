"""Prepared canonical subset; status/progress/hooks/publication have separate owners."""

from dataclasses import dataclass
from typing import Protocol

from ..state.extensions import PluginDocuments
from ..state.history import CompactionEntry, InputHistory
from .checkpoint.contracts import Checkpoint


@dataclass(frozen=True, repr=False)
class CompactedState:
    """Candidate effects only; cannot replace scene/control/clock or arbitrary session fields.

    This is not a successful compaction receipt. No state/checkpoint is published.
    The preparation owner must still produce plugin deltas and progress/status;
    callers must validate binding/checksums before adopting this subset.
    """

    history: InputHistory
    story_summary: str
    plugin_state: PluginDocuments
    entry: CompactionEntry
    checkpoint: Checkpoint


class Clock(Protocol):
    """The checkpoint's `created_at`, read once under the session lock by the operation owner.

    Source: `datetime.now(UTC).isoformat()` (runner.py 3490), an ISO-8601 string with offset.
    """

    def __call__(self) -> str: ...
