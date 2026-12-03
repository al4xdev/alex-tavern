from dataclasses import dataclass

from ...contracts import ScenarioDefinition
from ...decode.contracts import Input as DecodeInput
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    relative_path: str | None = None
    document: DecodeInput | None = None
    definition: ScenarioDefinition | None = None
