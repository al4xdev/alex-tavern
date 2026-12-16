"""Known schema vocabulary is a recursive record, not a JSON/object domain bag."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, NewType

from backend_logic.storage.files import JsonValue

Kind = Literal["object", "array", "string", "null", "boolean", "integer", "number"]
Keyword = Literal[
    "type",
    "enum",
    "const",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "title",
    "description",
]
ItemCount = NewType("ItemCount", int)
TextLength = NewType("TextLength", int)
DefinitionIdentity = NewType("DefinitionIdentity", int)


@dataclass
class EnumConstraint:
    # JSON here is literal comparison data, not an encoded schema/domain record.
    values: tuple[JsonValue, ...] = field(repr=False)


@dataclass
class ConstConstraint:
    value: JsonValue = field(repr=False)


@dataclass
class Annotation:
    # Descriptive external schema data, not another schema or a domain record.
    value: JsonValue = field(repr=False)


@dataclass
class Definition:
    """Finite typed tree; constructing it alone does not admit syntax, ranges or regexes.

    ConstConstraint(None) and Annotation(None) carry explicit literal null. Other
    nullable slots have the same validation meaning when absent or null; keyword_order
    retains their wire presence and every node's original insertion order. It contains
    known keyword names only, never a duplicate copy of the source schema. A directly
    authored tree without wire ordering uses the encoder's explicit local order.
    Single/union type forms,
    empty properties/required/enum and explicit additional=True remain representable.
    Constraints may coexist without a type keyword and apply to matching value kinds.
    """

    types: Kind | tuple[Kind, ...] | None = None
    enum: EnumConstraint | None = field(default=None, repr=False)
    const: ConstConstraint | None = field(default=None, repr=False)
    properties: dict[str, AdmittedSchema] | None = field(default=None, repr=False)
    required: tuple[str, ...] | None = None
    additional: bool | AdmittedSchema | None = field(default=None, repr=False)
    items: AdmittedSchema | None = field(default=None, repr=False)
    min_items: ItemCount | None = None
    max_items: ItemCount | None = None
    min_length: TextLength | None = None
    max_length: TextLength | None = None
    pattern: str | None = field(default=None, repr=False)
    minimum: int | float | None = None
    maximum: int | float | None = None
    title: Annotation | None = field(default=None, repr=False)
    description: Annotation | None = field(default=None, repr=False)
    keyword_order: tuple[Keyword, ...] = ()


AdmittedSchema = NewType("AdmittedSchema", Definition)
SchemaDocument = NewType("SchemaDocument", dict[str, JsonValue])

ErrorCode = Literal[
    "invalid_definition",
    "unsupported_keyword",
    "invalid_type",
    "invalid_constraint",
    "invalid_pattern",
    "cyclic_definition",
]


class DefinitionError(ValueError):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code
