from typing import Self

from ...characters.contracts import ActorId
from ...scene.hearing import run as hearing
from ...scene.hearing.contracts import Input as HearingInput
from .container import Container
from .contracts import Input, ProposedEvent, ScopedEvent


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_occurrences(self) -> Self:
        """Require input; first SIX admissible nonblank proposals in original order.

        Subject Narrator OR registered present nonreserved actor. Do not resolve Player
        using control or accept an unknown actor merely because malformed presence lists
        it. Those reject stronger than old helper probes, not valid schema/cast profiles.
        Empty witness lists still consume a slot. No event/content dedupe, current-scene
        re-clamp, canonical mutation, semantic confirmation or event-index reassignment.
        Strip content edges only by constructing fresh selected records. Set selected,
        preserving each original source_index and requested witness tuple. Canonical
        inputs already have known EventKind/typed reference fields, not arbitrary JSON.
        Require nonnegative nonbool strictly increasing source indices across ALL
        proposals before selection; a bad late index is not hidden by the cap.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Perception selection requires input")
        previous = -1
        for event in initial.proposals:
            index = event.source_index
            if type(index) is not int or index < 0 or index <= previous:
                raise ValueError("Invalid perception source index")
            previous = index
        selected: list[ProposedEvent] = []
        for event in initial.proposals:
            subject = event.subject
            if subject != "Narrator" and (
                subject == "Player"
                or subject not in initial.cast
                or subject not in initial.scene.present_characters
            ):
                continue
            content = event.content.strip()
            if not content:
                continue
            selected.append(
                ProposedEvent(event.source_index, event.kind, subject, content, event.witnesses)
            )
            if len(selected) == 6:
                break
        self.container.selected = selected
        return self

    def scope_witnesses(self) -> Self:
        initial, selected = self.container.input, self.container.selected
        if initial is None or selected is None:
            raise RuntimeError("Perception scoping requires selected proposals")
        present = set(initial.scene.present_characters)
        scoped: list[ScopedEvent] = []
        for event in selected:
            witnesses: list[ActorId] = []
            seen: set[ActorId] = set()
            for actor in event.witnesses:
                if (
                    actor in seen
                    or actor in {"Player", "Narrator"}
                    or actor == event.subject
                    or actor not in initial.cast
                    or actor not in present
                ):
                    continue
                seen.add(actor)
                if event.subject == "Narrator" or hearing.run(
                    HearingInput(initial.scene.zones, initial.scene.positions, actor, event.subject)
                ):
                    witnesses.append(actor)
            scoped.append(
                ScopedEvent(
                    event.source_index,
                    event.kind,
                    event.subject,
                    event.content,
                    tuple(witnesses),
                    len(set(event.witnesses) - {event.subject}),
                )
            )
        self.container.scoped = tuple(scoped)
        return self

    def materialize(self) -> tuple[ScopedEvent, ...]:
        if self.container.scoped is None:
            raise RuntimeError("Perception requires completed witness scoping")
        return self.container.scoped
