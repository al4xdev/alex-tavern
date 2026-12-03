from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ...contracts import ScenarioDefinition


@dataclass
class Container:
    input: ScenarioDefinition | None = None
    document: dict[str, JsonValue] | None = None
