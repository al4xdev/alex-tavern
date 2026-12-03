from dataclasses import dataclass

from ..contracts import PresetName


@dataclass
class Container:
    input: str | None = None
    normalized: str | None = None
    name: PresetName | None = None
