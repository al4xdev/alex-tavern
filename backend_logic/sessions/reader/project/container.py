from dataclasses import dataclass

from ..contracts import ReaderDecision, ReaderHistory, ReaderScene
from .contracts import EventProjection, Input, Scope


@dataclass(repr=False)
class Container:
    input: Input | None = None
    scope: Scope | None = None
    history: list[ReaderHistory] | None = None
    occurrences: EventProjection | None = None
    scene: ReaderScene | None = None
    decisions: list[ReaderDecision] | None = None
