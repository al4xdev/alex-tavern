from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ..contracts import AdmittedSchema


@dataclass
class Container:
    input: AdmittedSchema | None = field(default=None, repr=False)
    document: dict[str, JsonValue] | None = field(default=None, repr=False)
    children_encoded: Literal[True] | None = None
