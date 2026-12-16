from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import PublicationStatus, WriteReceipt

from ..contracts import Configuration


@dataclass
class Output:
    configuration: Configuration
    publication: Literal[PublicationStatus.DURABLE]
    receipt: WriteReceipt


class ConfigResultError(RuntimeError):
    def __init__(self, receipt: WriteReceipt) -> None:
        self.receipt = receipt
        super().__init__("Config result failed after write; inspect the publication receipt")
