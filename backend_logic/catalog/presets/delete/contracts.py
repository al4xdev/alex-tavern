from dataclasses import dataclass

from ..contracts import PresetName


@dataclass
class Input:
    name: str
    expected_revision: int


@dataclass
class Output:
    name: PresetName
    removed: bool
