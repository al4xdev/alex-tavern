"""Private canonical values from models.py82–107; construction is not admission."""

from dataclasses import dataclass
from typing import NewType

ActorId = NewType("ActorId", str)


@dataclass(repr=False)
class Mind:
    name: str
    personality: str
    knowledge: list[str]
    current_mood: str


@dataclass(repr=False)
class Body:
    name: str
    physical_description: str
    outfit: str


@dataclass(repr=False)
class Character:
    mind: Mind
    body: Body
