from dataclasses import dataclass

from ....state.history import CompactionEntry
from ..contracts import Checkpoint


@dataclass(frozen=True, repr=False)
class Input:
    checkpoint: Checkpoint
    entry: CompactionEntry
    expected_parent: str | None
