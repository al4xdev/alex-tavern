from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from backend_logic.storage.files import JsonValue, WriteReceipt

from ...characters.contracts import CharacterDefinition
from ..contracts import PresetName, PresetRecord, PresetView, RecordRead
from .contracts import AvatarSelection, Input


@dataclass
class Container:
    input: Input | None = None
    name: PresetName | None = None
    character: CharacterDefinition | None = None
    builtin_read: RecordRead | None = None
    current_read: RecordRead | None = None
    builtin_absent: Literal[True] | None = None
    avatar: AvatarSelection | None = None
    timestamp: datetime | None = None
    revision: int | None = None
    created_at: datetime | None = None
    record: PresetRecord | None = None
    document: dict[str, JsonValue] | None = None
    relative_path: str | None = None
    view: PresetView | None = None
    receipt: WriteReceipt | None = None
