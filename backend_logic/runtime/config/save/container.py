from dataclasses import dataclass, field

from backend_logic.storage.files import JsonValue, WriteReceipt

from ..contracts import Configuration
from ..encode.contracts import PrivateConfigDocument


@dataclass
class Container:
    input: JsonValue = field(default=None, repr=False)
    configuration: Configuration | None = field(default=None, repr=False)
    document: PrivateConfigDocument | None = field(default=None, repr=False)
    receipt: WriteReceipt | None = None
