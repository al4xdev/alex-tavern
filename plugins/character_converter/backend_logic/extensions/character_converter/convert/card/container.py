from dataclasses import dataclass, field
from typing import Literal

from backend_logic.commands.contracts import CommandFile
from backend_logic.storage.files import JsonValue

from ...contracts import Card, CardChunk


@dataclass(repr=False)
class Container:
    input: CommandFile | None = None
    kind: Literal["png", "json"] | None = None
    # The UTF-8 JSON bytes of the card and the label used in decoding errors.
    document_bytes: bytes | None = None
    label: str | None = None
    chunk: CardChunk | None = None
    document: dict[str, JsonValue] = field(default_factory=dict)
    decoded: bool = False
    card: Card | None = None
