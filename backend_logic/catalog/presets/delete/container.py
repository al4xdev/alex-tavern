from dataclasses import dataclass
from typing import Literal

from ..contracts import PresetName, RecordRead
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    name: PresetName | None = None
    builtin_read: RecordRead | None = None
    current_read: RecordRead | None = None
    builtin_absent: Literal[True] | None = None
    revision_admitted: Literal[True] | None = None
    removed: bool | None = None
