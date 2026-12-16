"""Raw JSON is deliberately untrusted until this process admits its authored fields."""

from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ..contracts import ScenarioDefinition


@dataclass
class Input:
    document: JsonValue


@dataclass
class Output:
    definition: ScenarioDefinition
