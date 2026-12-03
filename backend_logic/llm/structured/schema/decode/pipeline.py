import math
import re
from typing import Self

from backend_logic.storage.files import JsonValue

from ..contracts import (
    AdmittedSchema,
    Annotation,
    ConstConstraint,
    Definition,
    DefinitionError,
    DefinitionIdentity,
    EnumConstraint,
    ItemCount,
    Keyword,
    Kind,
    TextLength,
)
from .container import ChildDefinition, Children, Container


def _kind(value: JsonValue) -> Kind:
    match value:
        case "object":
            return "object"
        case "array":
            return "array"
        case "string":
            return "string"
        case "null":
            return "null"
        case "boolean":
            return "boolean"
        case "integer":
            return "integer"
        case "number":
            return "number"
        case _:
            raise DefinitionError("invalid_type")


def _types(value: JsonValue) -> Kind | tuple[Kind, ...] | None:
    if value is None:
        return None
    if isinstance(value, list):
        if not value:
            raise DefinitionError("invalid_type")
        return tuple(_kind(item) for item in value)
    return _kind(value)


def _literal(value: JsonValue, ancestors: frozenset[int]) -> JsonValue:
    """Detach literal JSON while rejecting cycles and nonfinite numeric leaves."""
    if isinstance(value, (dict, list)):
        identity = id(value)
        if identity in ancestors:
            raise DefinitionError("cyclic_definition")
        lineage = ancestors | {identity}
        if isinstance(value, dict):
            return {key: _literal(item, lineage) for key, item in value.items()}
        return [_literal(item, lineage) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise DefinitionError("invalid_constraint")
    return value


def _count(value: JsonValue) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DefinitionError("invalid_constraint")
    return value


def _number(value: JsonValue) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DefinitionError("invalid_constraint")
    if isinstance(value, float) and not math.isfinite(value):
        raise DefinitionError("invalid_constraint")
    return value


def _ordered_bounds(document: dict[str, JsonValue], lower: str, upper: str) -> None:
    if lower not in document or upper not in document:
        return
    minimum = _number(document[lower])
    maximum = _number(document[upper])
    # The source compares explicitly paired slots even when one is null. Keep
    # rejection, but classify it rather than exposing Python's comparison error.
    if minimum is None or maximum is None or minimum > maximum:
        raise DefinitionError("invalid_constraint")


def _keyword(value: str) -> Keyword:
    match value:
        case (
            "type"
            | "enum"
            | "const"
            | "properties"
            | "required"
            | "additionalProperties"
            | "items"
            | "minItems"
            | "maxItems"
            | "minLength"
            | "maxLength"
            | "pattern"
            | "minimum"
            | "maximum"
            | "description"
            | "title"
        ):
            return value
        case _:
            raise DefinitionError("unsupported_keyword")


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: JsonValue) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def read_local(self, *, ancestors: frozenset[DefinitionIdentity]) -> Self:
        """Require an object, reject unsupported keywords and ancestor identity cycles.

        Admit the source keywords, known type names/nonempty type unions,
        literal enum/const, nonnegative counts, ordered bounds, compiled-valid pattern
        and literal JSON annotations. Bool is not a numeric bound/count. This is a JSON
        boundary, so nonfinite literals are invalid. Root need NOT declare object.
        Preserve empty/duplicate enum and union entries supported by the source;
        output equality/type semantics belong to the later value-validation process.
        Preserve present-null slots and insertion order for exact request serialization.
        Malformed paired bounds fail rather than leaking Python comparison errors.
        Populate draft local fields, typed child sources and lineage for descendants.
        Never return a partially admitted root or mutate the external definition.
        """
        self.container.draft = None
        self.container.children = None
        self.container.lineage = None
        self.container.children_decoded = None
        document = self.container.input
        if not isinstance(document, dict):
            raise DefinitionError("invalid_definition")
        identity = DefinitionIdentity(id(document))
        if identity in ancestors:
            raise DefinitionError("cyclic_definition")
        draft = Definition(
            keyword_order=tuple(_keyword(key) for key in document),
            types=_types(document.get("type")),
        )
        children = Children()
        enumeration = document.get("enum")
        if enumeration is not None:
            if not isinstance(enumeration, list):
                raise DefinitionError("invalid_constraint")
            draft.enum = EnumConstraint(
                tuple(
                    _literal(item, frozenset({id(document), id(enumeration)}))
                    for item in enumeration
                )
            )
        if "const" in document:
            draft.const = ConstConstraint(_literal(document["const"], frozenset({id(document)})))

        properties = document.get("properties")
        if properties is not None:
            if not isinstance(properties, dict) or any(
                not isinstance(child, dict) for child in properties.values()
            ):
                raise DefinitionError("invalid_constraint")
            children.properties = dict(properties)
        required = document.get("required")
        if required is not None:
            if not isinstance(required, list):
                raise DefinitionError("invalid_constraint")
            names: list[str] = []
            for name in required:
                if not isinstance(name, str):
                    raise DefinitionError("invalid_constraint")
                names.append(name)
            draft.required = tuple(names)
        additional = document.get("additionalProperties")
        if isinstance(additional, bool):
            draft.additional = additional
        elif isinstance(additional, dict):
            children.additional = ChildDefinition(additional)
        elif additional is not None:
            raise DefinitionError("invalid_constraint")
        items = document.get("items")
        if items is not None:
            if not isinstance(items, dict):
                raise DefinitionError("invalid_constraint")
            children.items = ChildDefinition(items)

        min_items = _count(document.get("minItems"))
        max_items = _count(document.get("maxItems"))
        min_length = _count(document.get("minLength"))
        max_length = _count(document.get("maxLength"))
        draft.min_items = None if min_items is None else ItemCount(min_items)
        draft.max_items = None if max_items is None else ItemCount(max_items)
        draft.min_length = None if min_length is None else TextLength(min_length)
        draft.max_length = None if max_length is None else TextLength(max_length)
        _ordered_bounds(document, "minItems", "maxItems")
        _ordered_bounds(document, "minLength", "maxLength")
        pattern = document.get("pattern")
        if pattern is not None:
            if not isinstance(pattern, str):
                raise DefinitionError("invalid_constraint")
            try:
                re.compile(pattern)
            except re.error:
                raise DefinitionError("invalid_pattern") from None
            draft.pattern = pattern
        draft.minimum = _number(document.get("minimum"))
        draft.maximum = _number(document.get("maximum"))
        _ordered_bounds(document, "minimum", "maximum")
        if "title" in document:
            draft.title = Annotation(_literal(document["title"], frozenset({id(document)})))
        if "description" in document:
            draft.description = Annotation(
                _literal(document["description"], frozenset({id(document)}))
            )
        self.container.draft = draft
        self.container.children = children
        self.container.lineage = ancestors | {identity}
        return self

    def decode_children(self) -> Self:
        # Import the recursive public composition after this module is initialized.
        from .run import run

        if (
            self.container.draft is None
            or self.container.children is None
            or self.container.lineage is None
        ):
            raise RuntimeError("child schema admission requires local definition")
        if self.container.children.properties is not None:
            self.container.draft.properties = {
                name: run(child, ancestors=self.container.lineage)
                for name, child in self.container.children.properties.items()
            }
        if self.container.children.items is not None:
            self.container.draft.items = run(
                self.container.children.items.document, ancestors=self.container.lineage
            )
        if self.container.children.additional is not None:
            self.container.draft.additional = run(
                self.container.children.additional.document, ancestors=self.container.lineage
            )
        self.container.children_decoded = True
        return self

    def materialize(self) -> AdmittedSchema:
        """Require all child calls completed; only then brand the detached definition.

        No output value, privacy, token budget or provider capability is admitted here.
        Shared sibling subtrees are legal; a node already in this ancestor path is not.
        """
        if (
            self.container.draft is None
            or self.container.children is None
            or self.container.lineage is None
            or self.container.children_decoded is not True
        ):
            raise RuntimeError("schema materialization requires completed child admission")
        return AdmittedSchema(self.container.draft)
