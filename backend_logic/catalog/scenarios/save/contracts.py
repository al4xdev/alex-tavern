from dataclasses import dataclass

from backend_logic.storage.files import PublicationStatus

from ..contracts import ScenarioDefinition


@dataclass
class Input:
    name: str
    definition: ScenarioDefinition


@dataclass
class Output:
    name: str
    publication: PublicationStatus
