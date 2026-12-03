from dataclasses import dataclass

from ....state.history import CompactionEntry, InputHistory
from ...checkpoint.contracts import Checkpoint


@dataclass(frozen=True, repr=False)
class Input:
    history: InputHistory
    story_summary: str
    checkpoint: Checkpoint
    entry: CompactionEntry
    expected_parent: str | None


@dataclass(frozen=True, repr=False)
class RestoredHistory:
    history: InputHistory
    story_summary: str
    restored_records: int
    preserved_through_turn: int
