from dataclasses import dataclass

from ....state.history import InputHistory, InputRecord


@dataclass(frozen=True, repr=False)
class Input:
    history: InputHistory
    keep_recent: int


@dataclass(frozen=True)
class NotNeeded:
    """Caller chooses manual/automatic status and progress; no history was evicted."""


@dataclass(frozen=True, repr=False)
class Partition:
    cutoff_turn_number: int
    max_turn_number: int
    evicted: list[InputRecord]
    kept: InputHistory


type Output = NotNeeded | Partition
