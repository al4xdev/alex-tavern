from dataclasses import dataclass

from backend_logic.world.scene.audience.contracts import Audience

from ....state.history import HistoryRecord
from .contracts import Input


@dataclass(repr=False)
class Container:
    input: Input | None = None
    audience: Audience | None = None
    records: list[HistoryRecord] | None = None
