from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue, PublicationStatus, WriteReceipt

from ..contracts import Configuration


@dataclass
class Missing:
    """Completed read observed FileNotFoundError, never JSON null or generic read failure."""


@dataclass
class Found:
    document: JsonValue = field(repr=False)


type ReadOutcome = Missing | Found


@dataclass
class Existing:
    configuration: Configuration


@dataclass
class Created:
    configuration: Configuration
    publication: Literal[PublicationStatus.DURABLE]
    receipt: WriteReceipt


type Output = Existing | Created
