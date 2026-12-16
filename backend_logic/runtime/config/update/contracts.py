from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import PublicationStatus, WriteReceipt

from ..contracts import Configuration

type Stage = Literal["load", "merge", "save", "result"]
type CompletedStage = Literal["load", "merge", "save"]


@dataclass(frozen=True)
class Effects:
    """Known receipts, not an assertion that an unreported failed call had no effects."""

    creation: WriteReceipt | None
    replacement: WriteReceipt | None


@dataclass
class Output:
    configuration: Configuration
    publication: Literal[PublicationStatus.DURABLE]
    creation_receipt: WriteReceipt | None
    receipt: WriteReceipt


class UpdateError(RuntimeError):
    """Outward-safe metadata; cause is private and must not be serialized/logged verbatim.

    The replacement receipt does not erase earlier default creation. In particular,
    NOT_PUBLISHED for replacement is not rollback of a previous DURABLE creation.
    Unknown receipt after an attempted call must not be converted into NOT_PUBLISHED.
    """

    def __init__(
        self, stage: Stage | None, completed: CompletedStage | None, effects: Effects
    ) -> None:
        super().__init__("Configuration update failed; inspect known effects before recovery")
        self.stage = stage
        self.completed = completed
        self.effects = effects
