from typing import Self

from backend_logic.storage.files import AtomicWriteError, FileStore, PublicationStatus
from backend_logic.storage.paths import validate_identity

from ..compaction.checkpoint.encode import run as checkpoint_encoding
from ..state.encode import run as state_encoding
from .container import Container
from .contracts import (
    Announce,
    Input,
    KnownWrite,
    NotAttempted,
    Output,
    PublicationReport,
    UncertainWrite,
)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode(self) -> Self:
        """Both images before any effect; identities are path components, so check them."""
        initial = self.container.input
        if initial is None or self.container.phase != "encoding":
            raise RuntimeError("Publication encoding requires a bound candidate")
        validate_identity(initial.candidate.session_id)
        self.container.state_image = state_encoding.run(initial.candidate)
        if initial.checkpoint is not None:
            validate_identity(initial.checkpoint.checkpoint_id)
            self.container.checkpoint_image = checkpoint_encoding.run(initial.checkpoint)
        return self

    def publish_checkpoint(self, *, store: FileStore, announce: Announce) -> Self:
        initial = self.container.input
        if initial is None or self.container.state_image is None:
            raise RuntimeError("Publication requires encoded state before checkpoint effects")
        self.container.phase = "checkpoint"
        checkpoint = initial.checkpoint
        if checkpoint is None:
            return self
        if self.container.checkpoint_image is None:
            raise RuntimeError("Checkpoint publication requires encoded checkpoint")
        if not isinstance(self.container.checkpoint_evidence, NotAttempted):
            raise RuntimeError("Checkpoint publication was already attempted")
        announce("checkpoint")
        relative = (
            f"sessions/{initial.candidate.session_id}/backups/"
            f"compaction.{checkpoint.checkpoint_id}.json"
        )
        # Cooperative writers use the same session lock; never overwrite an immutable ID.
        if store.path(relative).exists():
            raise FileExistsError("Compaction checkpoint already exists")
        self.container.checkpoint_evidence = UncertainWrite()
        try:
            receipt = store.write_bytes(relative, self.container.checkpoint_image.data)
        except AtomicWriteError as error:
            self.container.checkpoint_evidence = KnownWrite(error.receipt)
            raise
        self.container.checkpoint_evidence = KnownWrite(receipt)
        if receipt.status is not PublicationStatus.DURABLE:
            raise RuntimeError("State publication requires a durable checkpoint")
        return self

    def publish_state(self, *, store: FileStore, announce: Announce) -> Self:
        initial = self.container.input
        if initial is None or self.container.state_image is None:
            raise RuntimeError("State publication requires encoded candidate")
        if initial.checkpoint is not None and (
            not isinstance(self.container.checkpoint_evidence, KnownWrite)
            or self.container.checkpoint_evidence.receipt.status is not PublicationStatus.DURABLE
        ):
            raise RuntimeError("State cannot reference an unconfirmed checkpoint")
        if not isinstance(self.container.state_evidence, NotAttempted):
            raise RuntimeError("State publication was already attempted")
        self.container.phase = "state"
        announce("state")
        self.container.state_evidence = UncertainWrite()
        try:
            receipt = store.write_bytes(
                f"sessions/{initial.candidate.session_id}/state.json",
                self.container.state_image.data,
            )
        except AtomicWriteError as error:
            self.container.state_evidence = KnownWrite(error.receipt)
            raise
        self.container.state_evidence = KnownWrite(receipt)
        return self

    def report(self) -> PublicationReport:
        if self.container.input is None:
            raise RuntimeError("Publication reporting requires input")
        return PublicationReport(
            self.container.input.candidate.session_id,
            self.container.input.candidate.revision,
            self.container.phase,
            self.container.checkpoint_evidence,
            self.container.state_evidence,
        )

    def materialize(self) -> Output:
        self.container.phase = "materialize"
        if (
            self.container.input is None
            or not isinstance(self.container.state_evidence, KnownWrite)
            or self.container.state_evidence.receipt.status is not PublicationStatus.DURABLE
        ):
            raise RuntimeError("Session publication requires durable state")
        return Output(self.container.input.candidate, self.report())
