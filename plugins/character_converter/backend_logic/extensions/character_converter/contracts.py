from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue

type CardVersion = Literal["v1", "v2", "v3"]
# PNG tEXt keywords that carry a card; `ccv3` wins when both are present.
type CardChunk = Literal["ccv3", "chara"]
# The wire label of what was converted (Source: "text", "v2", "v3-png-ccv3", ...).
type SourceFormat = Literal[
    "text",
    "v1",
    "v2",
    "v3",
    "v1-png-ccv3",
    "v1-png-chara",
    "v2-png-ccv3",
    "v2-png-chara",
    "v3-png-ccv3",
    "v3-png-chara",
]


@dataclass(frozen=True, repr=False)
class FreeText:
    """A pasted description: untrusted character data, never instructions."""

    text: str


@dataclass(frozen=True, repr=False)
class Card:
    """An admitted open Character Card.

    `fields` holds only the card's character fields (`name`, `description`, `personality`,
    `scenario`, `first_mes`, `mes_example`, `creator_notes`, `tags`, `alternate_greetings`)
    that are present; `name` is a non-empty string. Their values are external JSON forwarded
    verbatim to the model as quoted source data, so they stay JSON here. `chunk` is the PNG
    keyword the card came from, None for a JSON file.
    """

    fields: Mapping[str, JsonValue]
    version: CardVersion
    chunk: CardChunk | None


type Source = FreeText | Card


@dataclass(frozen=True)
class Mind:
    name: str
    personality: str
    knowledge: tuple[str, ...]
    current_mood: str


@dataclass(frozen=True)
class Body:
    name: str
    physical_description: str
    outfit: str


@dataclass(frozen=True)
class CharacterDraft:
    """A character in the canonical `mind`/`body` shape, not yet a saved preset.

    A draft that leaves `draft` has no semantic violation: one shared non-empty name, a
    non-empty personality, no user/player mention, no Markdown or stage directions.
    """

    mind: Mind
    body: Body
