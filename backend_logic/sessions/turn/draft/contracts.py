from dataclasses import dataclass

from ...compaction.checkpoint.contracts import Checkpoint
from ...compaction.contracts import CompactedState
from ...state.contracts import SessionState
from ...state.history import UndoSnapshot
from ..input.contracts import ResolvedInput
from ..prepare.contracts import PreparedInput


@dataclass(frozen=True, repr=False)
class Input:
    prepared: PreparedInput
    compaction: CompactedState | None


@dataclass(frozen=True, repr=False)
class InputDraft:
    state: SessionState
    base_revision: int
    turn_number: int
    anchor: UndoSnapshot
    move: ResolvedInput
    checkpoint: Checkpoint | None
