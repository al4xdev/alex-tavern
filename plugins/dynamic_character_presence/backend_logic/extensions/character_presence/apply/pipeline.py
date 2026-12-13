from typing import Self

from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.scene.presence import run as admitting
from backend_logic.world.scene.presence.contracts import Input as PresenceInput

from ..contracts import Applied, Rejected
from .container import Container
from .contracts import Input


class Pipe:
    """Every refusal is `Rejected` (journaled by the caller); the beat still commits.

    Nothing is told to the Director: in particular the controlled character can never
    leave, but that refusal is program-only, exactly like the core presence edit.
    """

    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("Presence application requires input")
        return self.container.input

    def check_routing(self) -> Self:
        initial = self._input()
        if set(initial.change.departures) & set(initial.speakers):
            self.container.output = Rejected("a departure was routed to speak in this beat")
        return self

    def compose(self) -> Self:
        """The draft's presence with the change, in cast order, Player sentinel last."""
        if self.container.output is not None:
            return self
        initial = self._input()
        state, change = initial.state, initial.change
        current = {item for item in state.scene.present_characters if item != "Player"}
        if set(change.arrivals) & current or not set(change.departures) <= current:
            self.container.output = Rejected("presence changed since the Director prompt")
            return self
        wanted = (current | set(change.arrivals)) - set(change.departures)
        self.container.requested = [
            *(str(actor) for actor in state.characters if actor in wanted),
            "Player",
        ]
        return self

    def admit(self) -> Self:
        """The core presence admission (cast, order, sentinel, controlled always present)."""
        if self.container.output is not None:
            return self
        initial, requested = self._input(), self.container.requested
        if requested is None:
            raise RuntimeError("Presence admission requires a composed list")
        state = initial.state
        try:
            admitted = admitting.run(
                PresenceInput(
                    requested, tuple(state.characters), state.control.controlled_character_id
                )
            )
        except ValueError as error:
            self.container.output = Rejected(str(error))
            return self
        self.container.admitted = admitted
        self.container.present = tuple(ActorId(item) for item in admitted if item != "Player")
        return self

    def check_fronts(self) -> Self:
        """A leaver must hold no open front seat or pending decision.

        The turn may not change front state after its admission (moods seam contract),
        so this plugin cannot reconcile fronts the way the human presence edit does; it
        refuses the departure instead of letting the commit fail.
        """
        if self.container.output is not None:
            return self
        initial = self._input()
        leaving = set(initial.change.departures)
        fronts = initial.state.front_state
        seated = any(
            front.status != "closed" and leaving & set(front.participants)
            for front in fronts.fronts
        )
        deciding = any(
            decision.status == "pending" and decision.actor_id in leaving
            for decision in fronts.decisions
        )
        if seated or deciding:
            self.container.output = Rejected(
                "a departure still holds an open narrative front or a pending decision"
            )
        return self

    def materialize(self) -> Applied | Rejected:
        if self.container.output is not None:
            return self.container.output
        initial, present = self._input(), self.container.present
        if present is None:
            raise RuntimeError("Presence application has not completed")
        return Applied(present, initial.change.arrivals, initial.change.departures)
