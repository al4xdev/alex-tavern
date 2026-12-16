from dataclasses import dataclass

from backend_logic.extensions.model import Request

from backend_logic.sessions.turn.input.contracts import InputTexts
from backend_logic.storage.files import JsonValue


@dataclass(frozen=True, repr=False)
class Fields:
    """The three corrected fields, in the order the request and schema name them."""

    speech: str
    thought: str
    action: str


@dataclass(repr=False)
class Container:
    input: InputTexts | None = None
    original: Fields | None = None
    request: Request | None = None
    answer: JsonValue = None
    answered: bool = False
    corrected: Fields | None = None
