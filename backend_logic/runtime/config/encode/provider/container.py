from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ...providers.contracts import ProviderRecord


@dataclass
class Container:
    input: ProviderRecord | None = field(default=None, repr=False)
    common: dict[str, JsonValue] | None = field(default=None, repr=False)
    extension: dict[str, JsonValue] | None = field(default=None, repr=False)
    extension_admitted: Literal[True] | None = None
    document: dict[str, JsonValue] | None = field(default=None, repr=False)
