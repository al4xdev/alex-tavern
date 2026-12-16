from typing import Self

from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.world.fronts.validate import run as validation
from backend_logic.world.fronts.validate.contracts import Input as GraphInput

from .container import Container
from .contracts import CapturedDecision, DecisionContext, Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_graph(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Decision capture requires input")
        initial = self.container.input
        validation.run(
            GraphInput(
                initial.front_state,
                frozenset(initial.characters),
                frozenset(
                    f"{entity.entity_id}.{dimension}"
                    for entity in initial.durable_state.physical_entities.values()
                    for dimension in entity.dimensions
                ),
            )
        )
        self.container.graph_checked = True
        return self

    def capture_references(self) -> Self:
        """Require graph admission; canonical mind names and present cast, no control marker."""
        if self.container.input is None or not self.container.graph_checked:
            raise RuntimeError("Reference capture requires graph admission")
        initial = self.container.input
        self.container.references = references.run(
            ReferenceInput(initial.characters, initial.scene)
        )
        return self

    def capture_scope(self) -> Self:
        """Require references; check owner/recipients/ambiguity and freeze scoped decisions."""
        if (
            self.container.input is None
            or not self.container.graph_checked
            or self.container.references is None
        ):
            raise RuntimeError("Scope capture requires graph and references")
        initial = self.container.input
        references = self.container.references
        # This refusal is global, even when the absent recipient is outside the focus.
        if any(
            item.status == "pending"
            and item.front_id is None
            and item.actor_id not in references.present
            for item in initial.front_state.decisions
        ):
            raise ValueError("Global decision recipient left; invalidate explicitly")
        self.container.owner = next(
            (front for front in initial.front_state.fronts if front.front_id == initial.front_id),
            None,
        )
        if initial.front_id is not None and (
            self.container.owner is None or self.container.owner.status != "active"
        ):
            raise ValueError("Decision proposal requires an active captured owner")
        self.container.allowed = tuple(
            identity
            for identity in references.present
            if self.container.owner is None or identity in self.container.owner.participants
        )
        self.container.pending = tuple(
            CapturedDecision(
                item.decision_id,
                item.front_id,
                item.actor_id,
                item.question,
                tuple(item.depends_on),
            )
            for item in initial.front_state.decisions
            if item.status == "pending"
            and item.front_id in {initial.front_id, None}
            and (item.front_id is not None or item.actor_id in self.container.allowed)
        )
        self.container.decision_keys = tuple(
            (item.actor_id, item.question) for item in self.container.pending
        )
        if len(self.container.decision_keys) != len(set(self.container.decision_keys)) or any(
            item.actor_id not in self.container.allowed for item in self.container.pending
        ):
            raise ValueError("Ambiguous or out-of-scope pending decision")
        self.container.context = DecisionContext(
            initial.game_revision,
            initial.front_state.revision,
            initial.front_id,
            self.container.owner.label if self.container.owner else None,
            tuple((identity, references.public(identity)) for identity in self.container.allowed),
            self.container.pending,
            tuple((event.event_id, event.public_reference) for event in initial.front_state.events),
        )
        return self

    def materialize(self) -> DecisionContext:
        if not self.container.graph_checked or self.container.context is None:
            raise RuntimeError("Decision capture has not completed")
        return self.container.context
