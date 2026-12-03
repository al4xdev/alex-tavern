from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.storage.files import WriteReceipt

from ..compaction.checkpoint.contracts import Checkpoint
from ..state.contracts import SessionId, SessionState


@dataclass(frozen=True, repr=False)
class Input:
    """A candidate whose binding the caller has ALREADY confirmed under the session lock.

    Each caller owns its own binding rules (whole input for a turn, stack top for a manual
    compaction); this frontier only encodes and writes. The type proves none of them.
    """

    candidate: SessionState
    checkpoint: Checkpoint | None


type Write = Literal["checkpoint", "state"]


class Announce(Protocol):
    """Called right before each write is attempted (Source `checkpointing`/`committing`).

    Raising stops the publication before that write; the error is reported like any other.
    """

    def __call__(self, write: Write) -> None: ...


@dataclass(frozen=True)
class NotAttempted:
    pass


@dataclass(frozen=True)
class UncertainWrite:
    """Store was entered but supplied no receipt; never infer rollback from absence."""


@dataclass(frozen=True)
class KnownWrite:
    receipt: WriteReceipt


type WriteEvidence = NotAttempted | UncertainWrite | KnownWrite
type Phase = Literal["binding", "encoding", "checkpoint", "state", "materialize"]


@dataclass(frozen=True)
class PublicationReport:
    """`binding` is reported by the callers, whose own checks precede this frontier."""

    session_id: SessionId
    revision: int
    phase: Phase
    checkpoint: WriteEvidence
    state: WriteEvidence


@dataclass(frozen=True, repr=False)
class Output:
    state: SessionState
    report: PublicationReport


class PublicationError(RuntimeError):
    def __init__(self, report: PublicationReport) -> None:
        self.report = report
        super().__init__(f"Session publication failed during {report.phase}; inspect receipts")


def binding_failure(candidate: SessionState) -> PublicationError:
    """The report of a caller whose binding check refused the candidate: nothing written."""
    return PublicationError(
        PublicationReport(
            candidate.session_id, candidate.revision, "binding", NotAttempted(), NotAttempted()
        )
    )
