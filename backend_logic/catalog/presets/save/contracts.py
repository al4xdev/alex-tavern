from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from backend_logic.storage.files import PublicationStatus, WriteReceipt

from ...characters.contracts import CharacterDefinition
from ..contracts import AvatarDefinition, PresetView, StoredAvatar


class Clock(Protocol):
    """Caller-owned time source; returns an aware UTC instant, sampled under the preset lock."""

    def now(self) -> datetime: ...


@dataclass
class Input:
    name: str
    character: CharacterDefinition
    avatar: AvatarDefinition | None
    expected_revision: int | None
    replace: bool


@dataclass
class AvatarSelection:
    """Completed admission/retention; None is an intentional avatar absence."""

    value: StoredAvatar | None


@dataclass
class Output:
    view: PresetView
    publication: Literal[PublicationStatus.DURABLE]


class PresetResultError(RuntimeError):
    """A published write must not become an unclassified result-construction failure."""

    def __init__(self, receipt: WriteReceipt) -> None:
        self.receipt = receipt
        super().__init__("Preset result failed after write; inspect the publication receipt")
