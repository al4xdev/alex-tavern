from dataclasses import dataclass

from ..contracts import PresetName, RecordRead, StoredAvatar
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    name: PresetName | None = None
    user_read: RecordRead | None = None
    builtin_read: RecordRead | None = None
    avatar: StoredAvatar | None = None
