from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ..contracts import Definition, DefinitionIdentity


@dataclass
class ChildDefinition:
    document: JsonValue = field(repr=False)


@dataclass
class Children:
    properties: dict[str, JsonValue] | None = field(default=None, repr=False)
    items: ChildDefinition | None = field(default=None, repr=False)
    additional: ChildDefinition | None = field(default=None, repr=False)


@dataclass
class Container:
    input: JsonValue = field(default=None, repr=False)
    draft: Definition | None = field(default=None, repr=False)
    children: Children | None = field(default=None, repr=False)
    lineage: frozenset[DefinitionIdentity] | None = None
    children_decoded: Literal[True] | None = None
