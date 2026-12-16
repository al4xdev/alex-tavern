from dataclasses import dataclass

from ..contracts import FrontState

# Source wording; persisted in decisions, so it is part of the schema, not a log string.
LEFT_THE_SCENE = "The actor left the scene through an administrative presence edit."


@dataclass(frozen=True, repr=False)
class Input:
    """`present` holds the new presence ids (the Player sentinel may be included; it never
    matches an actor). The input state is never mutated."""

    fronts: FrontState
    present: frozenset[str]
