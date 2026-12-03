from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from .contracts import Input, RecordedRequest


@dataclass(repr=False)
class Container:
    input: Input | None = None
    fields: dict[str, JsonValue] | None = None
    output: RecordedRequest | None = None
