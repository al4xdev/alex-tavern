"""Completed record I/O is distinct from a not-yet-executed parent stage."""

from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue

from ...contracts import PresetName


@dataclass
class Input:
    name: PresetName
    directory: Literal["presets", "characters"]


@dataclass
class DocumentRead:
    """Completed I/O. None means missing file or JSON null, per the source preset contract."""

    value: JsonValue
