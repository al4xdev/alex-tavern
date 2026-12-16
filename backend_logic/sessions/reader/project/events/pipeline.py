from typing import Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.identity.text import run as projecting
from backend_logic.world.characters.identity.text.contracts import Input as TextInput
from backend_logic.world.fronts.events.witnessed import run as observing
from backend_logic.world.fronts.events.witnessed.contracts import Input as WitnessInput
from backend_logic.world.physical.contracts import PhysicalDimension

from ...contracts import ObservedTag, ReaderEvent
from ..contracts import EventProjection
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_observations(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Reader events require fronts and identity scope")
        self.container.witnessed = observing.run(
            WitnessInput(
                self.container.input.fronts.events,
                self.container.input.scope.viewer.routing_id,
            )
        )
        return self

    def project_observations(self) -> Self:
        """Require witnessed occurrences; source reader_state144–188/193.

        Source-front labels only for participant viewer, never front situation/beat.
        TextInput prose only, complete Scope names/people/viewer. Project public ref,
        permitted front label, content, receipt.key. Witness labels clip to present+
        viewer, dedupe by ActorId preserving order (NOT by label). Emit ReaderEvent
        with original event_id/kind/turn and projected fields. For each receipt,
        overwrite tag by ORIGINAL (key,dimension), keeping first insertion order:
        projected entity_key, closed dimension/to_state, observation, projected public
        source. Different keys may share a display label; never merge on that label.
        visible_sources maps occurrence id to projected ref. Detach outputs, no world
        lookups or state mutation; empty list is valid EventProjection([],[],{}).
        """
        initial, witnessed = self.container.input, self.container.witnessed
        if initial is None or witnessed is None:
            raise RuntimeError("Reader event projection requires witnessed occurrences and scope")
        scope = initial.scope
        viewer = scope.viewer.routing_id
        eligible = set(scope.present) | {viewer}
        front_labels = {
            front.front_id: front.label
            for front in initial.fronts.fronts
            if viewer in front.participants
        }

        def project(text: str) -> str:
            return projecting.run(
                TextInput(text, scope.canonical_names, scope.people, viewer, "prose")
            )

        events: list[ReaderEvent] = []
        observations: dict[tuple[str, PhysicalDimension], ObservedTag] = {}
        visible_sources: dict[str, str] = {}
        for event in witnessed:
            source_reference = project(event.public_reference)
            source_front = (
                front_labels.get(event.origin_front_id)
                if event.origin_front_id is not None
                else None
            )
            audience: list[str] = []
            seen: set[ActorId] = set()
            for actor in event.witness_ids:
                if actor in eligible and actor not in seen:
                    audience.append(scope.labels[actor])
                    seen.add(actor)
            events.append(
                ReaderEvent(
                    event.event_id,
                    source_reference,
                    project(source_front) if source_front is not None else None,
                    event.event_kind,
                    project(event.content),
                    audience,
                    event.turn_number,
                )
            )
            for receipt in event.physical_changes:
                # Raw keys identify observations; projected labels need not be unique.
                observations[(receipt.key, receipt.dimension)] = ObservedTag(
                    project(receipt.key),
                    receipt.dimension,
                    receipt.to_state,
                    "observation",
                    source_reference,
                )
            visible_sources[event.event_id] = source_reference
        self.container.output = EventProjection(
            events, list(observations.values()), visible_sources
        )
        return self

    def materialize(self) -> EventProjection:
        if self.container.output is None:
            raise RuntimeError("Reader observed events have not completed")
        return self.container.output
