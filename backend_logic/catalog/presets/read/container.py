from dataclasses import dataclass

from ..contracts import LocatedPreset, PresetName, PresetView, RecordRead
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    name: PresetName | None = None
    user_read: RecordRead | None = None
    builtin_read: RecordRead | None = None
    selected: LocatedPreset | None = None
    view: PresetView | None = None
