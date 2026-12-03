from dataclasses import dataclass

from ..contracts import ScenarioDefinition


@dataclass
class Input:
    name: str | None


@dataclass
class Output:
    available: tuple[str, ...]
    selected_name: str
    definition: ScenarioDefinition
