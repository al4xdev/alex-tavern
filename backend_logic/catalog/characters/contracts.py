"""Private character authoring values; omissions here are not persisted-session defaults."""

from dataclasses import dataclass, field


@dataclass
class MindDefinition:
    name: str
    personality: str = ""
    knowledge: list[str] = field(default_factory=list)
    current_mood: str = ""


@dataclass
class BodyDefinition:
    name: str
    physical_description: str = ""
    outfit: str = ""


@dataclass
class CharacterDefinition:
    mind: MindDefinition
    body: BodyDefinition
