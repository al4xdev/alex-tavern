"""Typed engine.output port from exported plugin contract and engine_io.py60–84.

The runtime binds SDK capabilities on its adapter, not an untyped Runner in each
context. Trusted plugins remain in-process; private context is NOT a model input.
"""

from dataclasses import dataclass, field
from typing import Protocol

from backend_logic.conversation.contracts import Operation
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.world.characters.contracts import ActorId


@dataclass(frozen=True)
class OutputTexts:
    operation: Operation
    viewer_id: ActorId
    texts: dict[str, str] = field(repr=False)

    def validate_transform(self, candidate: OutputTexts) -> None:
        if not isinstance(candidate, OutputTexts):
            raise TypeError("engine.output must return OutputTexts")
        if (candidate.operation, candidate.viewer_id) != (self.operation, self.viewer_id):
            raise ValueError("engine.output cannot change operation or viewer")
        if not isinstance(candidate.texts, dict) or set(candidate.texts) != set(self.texts):
            raise ValueError("Conversation transforms must preserve text keys")
        for key, value in candidate.texts.items():
            if not isinstance(value, str):
                raise TypeError("Conversation texts must be strings")
            if bool(self.texts[key].strip()) != bool(value.strip()):
                raise ValueError("Conversation transforms cannot populate or erase a field")


@dataclass(frozen=True, repr=False)
class OutputContext:
    state: SessionState
    turn_number: int
    operation_id: str


class OutputFilter(Protocol):
    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        """Ordered strict engine.output chain, validating EACH registration's result.

        Adapter owns runtime/SDK bindings and fresh per-handler drafts. Required
        failures propagate without disabling registration; cancellation propagates.
        This port grants no automatic retry or invocation of narrative generators.
        """
        ...
