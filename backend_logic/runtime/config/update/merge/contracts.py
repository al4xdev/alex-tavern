from dataclasses import dataclass, field
from typing import NewType

from backend_logic.storage.files import JsonValue

from ...contracts import Configuration


@dataclass
class Input:
    current: Configuration = field(repr=False)
    submission: dict[str, JsonValue] = field(repr=False)


# Sensitive normalized submission, still not an admitted Configuration or public view.
UpdateCandidate = NewType("UpdateCandidate", dict[str, JsonValue])
