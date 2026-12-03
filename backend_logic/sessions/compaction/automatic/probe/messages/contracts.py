from dataclasses import dataclass

from backend_logic.llm.request.contracts import Message

from ..user.tail.contracts import TailProbe


@dataclass(frozen=True, repr=False)
class MessagesProbe:
    """The complete probe: private products plus exactly (system, user) wire messages.

    Messages are untrimmed and unadapted: no language, punctuation, schema or budget policy.
    """

    tail: TailProbe
    messages: tuple[Message, ...]
