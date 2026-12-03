import json
from typing import Self

from ..capture.contracts import DecisionContext
from .container import Container
from .contracts import DecisionEnvelope, PublicDecision


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: DecisionContext) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def index_references(self) -> Self:
        """Require admitted immutable capture; index exact actor/event references."""
        if self.container.input is None or self.container.indexed:
            raise RuntimeError("Decision reference indexing requires fresh input")
        self.container.names = dict(self.container.input.actors)
        self.container.events = dict(self.container.input.event_references)
        self.container.indexed = True
        return self

    def project_pending(self) -> Self:
        """Require indexes; preserve order, omit missing/empty event refs, never ID fallback."""
        if self.container.input is None or not self.container.indexed or self.container.projected:
            raise RuntimeError("Decision projection requires reference indexes")
        # Unknown/blank event references stay private; decision dependencies are
        # not public event references. Preserve repeated references and their order.
        self.container.pending = [
            PublicDecision(
                actor_ref=self.container.names[item.actor_id],
                front=self.container.input.owner_front_reference
                if item.front_id is not None
                else None,
                question=item.question,
                depends_on_events=[
                    self.container.events[ref]
                    for ref in item.depends_on
                    if self.container.events.get(ref)
                ],
            )
            for item in self.container.input.pending
        ]
        self.container.envelope = DecisionEnvelope(
            front=self.container.input.owner_front_reference,
            decisions=self.container.pending,
        )
        self.container.projected = True
        return self

    def render(self) -> Self:
        """Require projection; encode closed envelope with Source JSON spacing/Unicode."""
        if (
            not self.container.projected
            or self.container.envelope is None
            or self.container.lines is not None
        ):
            raise RuntimeError("Decision rendering requires a projected envelope")
        self.container.lines = (
            "PENDING DECISIONS IN THIS FRONT:",
            json.dumps(self.container.envelope, ensure_ascii=False),
        )
        return self

    def materialize(self) -> tuple[str, str]:
        if not self.container.projected or self.container.lines is None:
            raise RuntimeError("Decision lines have not completed")
        return self.container.lines
