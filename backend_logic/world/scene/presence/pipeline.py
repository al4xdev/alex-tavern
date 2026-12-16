from typing import Self

from ...characters.contracts import ActorId
from .container import Container
from .contracts import Input, Presence


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def confirm_sentinel(self) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presence admission requires input")
        requested = initial.requested
        if not requested:
            raise ValueError("present_characters cannot be empty.")
        if requested.count("Player") != 1 or requested[-1] != "Player":
            raise ValueError('present_characters must end with exactly one "Player" marker.')
        self.container.actors = [ActorId(item) for item in requested[:-1]]
        return self

    def confirm_actors(self) -> Self:
        """Source checks, in its order. Divergence: messages never list the offending ids."""
        initial, actors = self.container.input, self.container.actors
        if initial is None or actors is None:
            raise RuntimeError("Actor admission requires the confirmed sentinel")
        if len(set(actors)) != len(actors):
            raise ValueError("present_characters contains duplicate character IDs.")
        if any(actor not in initial.cast for actor in actors):
            raise ValueError("present_characters references unknown character IDs.")
        if actors != [actor for actor in initial.cast if actor in actors]:
            raise ValueError("present_characters must preserve the canonical order of characters.")
        if initial.controlled not in actors:
            raise ValueError("The controlled character must always be present.")
        presence: Presence = [*actors, "Player"]
        self.container.output = presence
        return self

    def materialize(self) -> Presence:
        if self.container.output is None:
            raise RuntimeError("Presence admission has not completed")
        return self.container.output
