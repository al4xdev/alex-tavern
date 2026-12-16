from dataclasses import dataclass

from backend_logic.storage.files import JsonValue, WriteReceipt

from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    relative_path: str | None = None
    document: dict[str, JsonValue] | None = None
    receipt: WriteReceipt | None = None
