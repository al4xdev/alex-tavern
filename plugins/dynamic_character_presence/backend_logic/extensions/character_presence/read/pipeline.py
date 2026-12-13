from typing import Self

from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId

from ..contracts import Change, Rejected, Unchanged
from .container import Container
from .contracts import Input


def _names(value: JsonValue) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return None
    return tuple(item for item in value if isinstance(item, str))


def _resolve(
    names: tuple[str, ...], entries: tuple[tuple[ActorId, str], ...]
) -> tuple[ActorId, ...]:
    """Ids in cast order; precondition: every name is one of `entries`."""
    chosen = frozenset(names)
    return tuple(actor for actor, name in entries if name in chosen)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def shape(self) -> Self:
        """Null (or nobody named) is no change; any other shape is refused, not repaired."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presence read requires input")
        value = initial.value
        if value is None:
            self.container.output = Unchanged()
            return self
        if not isinstance(value, dict) or set(value) != {"arrivals", "departures"}:
            self.container.output = Rejected("presence_update is not the declared object")
            return self
        arrivals, departures = _names(value["arrivals"]), _names(value["departures"])
        if arrivals is None or departures is None:
            self.container.output = Rejected("presence_update lists must hold names")
            return self
        if not arrivals and not departures:
            self.container.output = Unchanged()
            return self
        self.container.arrivals = arrivals
        self.container.departures = departures
        return self

    def resolve(self) -> Self:
        """Names become ids against the beat's own roster; duplicates and strangers refuse."""
        if self.container.output is not None:
            return self
        initial, arrivals, departures = (
            self.container.input,
            self.container.arrivals,
            self.container.departures,
        )
        if initial is None or arrivals is None or departures is None:
            raise RuntimeError("Presence resolution requires a shaped proposal")
        roster = initial.roster
        if len(set(arrivals)) != len(arrivals) or len(set(departures)) != len(departures):
            self.container.output = Rejected("presence_update repeats a name")
            return self
        if not set(arrivals) <= {name for _, name in roster.absent}:
            self.container.output = Rejected("an arrival is not elsewhere")
            return self
        if not set(departures) <= {name for _, name in roster.present}:
            self.container.output = Rejected("a departure is not in the scene")
            return self
        self.container.output = Change(
            _resolve(arrivals, roster.absent), _resolve(departures, roster.present)
        )
        return self

    def materialize(self) -> Change | Rejected | Unchanged:
        if self.container.output is None:
            raise RuntimeError("Presence read has not completed")
        return self.container.output
