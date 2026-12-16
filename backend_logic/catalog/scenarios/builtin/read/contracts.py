from dataclasses import dataclass

from ...contracts import ScenarioDefinition


@dataclass
class Input:
    name: str


@dataclass
class Output:
    definition: ScenarioDefinition
