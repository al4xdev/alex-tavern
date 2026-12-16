from dataclasses import dataclass

from ..contracts import ScenarioDefinition
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    available: tuple[str, ...] | None = None
    selected_name: str | None = None
    definition: ScenarioDefinition | None = None
