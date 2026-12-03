from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ...providers.contracts import ProviderId
from .contracts import Input


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    document: dict[str, JsonValue] | None = field(default=None, repr=False)
    schema_assigned: Literal[True] | None = None
    visited: set[ProviderId] = field(default_factory=set)
