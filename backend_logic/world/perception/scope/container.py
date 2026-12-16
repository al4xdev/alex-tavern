from dataclasses import dataclass

from .contracts import Input, ProposedEvent, ScopedEvent


@dataclass(repr=False)
class Container:
    input: Input | None = None
    selected: list[ProposedEvent] | None = None
    scoped: tuple[ScopedEvent, ...] | None = None
