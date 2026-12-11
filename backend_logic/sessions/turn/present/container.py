from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.reader.contracts import ReaderHistory
from backend_logic.sessions.reader.project.contracts import Scope
from backend_logic.sessions.state.history import ContentType
from backend_logic.sessions.turn.execute.contracts import TurnResult
from backend_logic.world.characters.contracts import ActorId

from .contracts import Input

# (turn_number, author routing id or Narrator, content type, viewer-projected text)
type ReceiptKey = tuple[int, ActorId | Literal["Narrator"], ContentType, str]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    scope: Scope | None = None
    receipts: dict[ReceiptKey, ReaderHistory] | None = None
    # The controlled actor's projection: what is retained and handed to the seam.
    projected: TurnResult | None = None
    output: TurnResult | None = None
