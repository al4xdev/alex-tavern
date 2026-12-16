from dataclasses import dataclass

from ..contracts import Origin


@dataclass
class Candidate:
    """Discovered filename stem, not yet an admitted PresetName; origin never changes."""

    name: str
    origin: Origin
