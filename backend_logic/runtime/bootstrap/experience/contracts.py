from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, NewType, Protocol

from backend_logic.storage.files import PublicationStatus, WriteReceipt

ExperienceId = NewType("ExperienceId", str)
type Stage = Literal["hub_sync", "activation", "environment"]


class Installer(Protocol):
    """Explicit trusted plugin-system port; implementations are not supplied by this skeleton.

    Synchronization may access the network; activation/rebuild mutate plugin state.
    No rollback or retry is implied. No operation may load a copied development environment.
    """

    def sync_hub(self, *, force: bool) -> None: ...
    def activate(self, experience_id: ExperienceId) -> None: ...
    def rebuild_environment(self) -> None: ...


@dataclass
class Failure:
    stage: Stage
    exception_kind: str


class Reporter(Protocol):
    """Private diagnostic sink; redact cause before logging, never expose raw cause in Output."""

    def deferred(self, failure: Failure, *, cause: Exception) -> None: ...


@dataclass
class Marker:
    experience_id: ExperienceId
    applied_at: datetime


@dataclass
class AlreadyRecorded:
    """Only a non-null completion sentinel was observed; no claim of revalidating installation."""

    kind: Literal["already_recorded"] = field(default="already_recorded", init=False)


@dataclass
class Applied:
    marker: Marker
    publication: Literal[PublicationStatus.DURABLE]
    kind: Literal["applied"] = field(default="applied", init=False)


@dataclass
class Deferred:
    failure: Failure
    kind: Literal["deferred"] = field(default="deferred", init=False)


type Output = AlreadyRecorded | Applied | Deferred


class BootstrapResultError(RuntimeError):
    def __init__(self, receipt: WriteReceipt) -> None:
        super().__init__("Bootstrap result failed after marker write; inspect the receipt")
        self.receipt = receipt
