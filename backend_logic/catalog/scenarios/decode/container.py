from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ..contracts import ScenarioDefinition
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    object_fields: dict[str, JsonValue] | None = None
    definition: ScenarioDefinition | None = None
