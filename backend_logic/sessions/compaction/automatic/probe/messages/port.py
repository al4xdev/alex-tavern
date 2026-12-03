from backend_logic.llm.request.contracts import Message
from backend_logic.sessions.turn.draft.contracts import InputDraft

from . import run as messaging


class DraftProbe:
    """Implements the assessment `Probe` port over one isolated draft.

    The caller owns the draft (pending input applied), the session lock and the scoped
    context. Each `build` composes the probe again from that draft and never mutates it.
    """

    def __init__(self, draft: InputDraft) -> None:
        self._draft = draft

    def build(self) -> tuple[Message, ...]:
        return messaging.run(self._draft).messages
