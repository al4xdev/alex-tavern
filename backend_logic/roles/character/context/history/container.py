from dataclasses import dataclass

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.perspective import PersonView

from .contracts import HistoryText, Input, ProjectedRow, VisibleRow


@dataclass(repr=False)
class Container:
    input: Input | None = None
    names: dict[ActorId, str] | None = None
    people: dict[ActorId, PersonView] | None = None
    # Set with people: False when the viewer has no identity ledger.
    ledgered: bool | None = None
    visible: list[VisibleRow] | None = None
    projected: list[ProjectedRow] | None = None
    selected: list[ProjectedRow] | None = None
    text: HistoryText | None = None
