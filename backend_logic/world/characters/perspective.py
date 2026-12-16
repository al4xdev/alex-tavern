"""Subjective identity and memory, never a source of public canonical facts."""

from dataclasses import dataclass

from .contracts import ActorId


@dataclass(repr=False)
class PersonView:
    known_name: str | None
    reference: str
    source_turn: int


@dataclass(repr=False)
class Perspective:
    initialized_turn: int
    processed_through_turn: int
    people: dict[ActorId, PersonView]
    recent_memory: list[str]
    memory_summary: str
    memory_through_turn: int
