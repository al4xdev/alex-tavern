from dataclasses import dataclass

from backend_logic.llm.request.contracts import Message
from backend_logic.sessions.turn.draft.contracts import InputDraft

from ..user.tail.contracts import TailProbe


@dataclass
class Container:
    input: InputDraft | None = None
    tail: TailProbe | None = None
    messages: tuple[Message, ...] | None = None
