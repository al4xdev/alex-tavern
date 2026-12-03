import re
from typing import Self

from backend_logic.storage.files import JsonValue

from ..schema.contracts import Kind
from .container import Child, Container, ForbiddenProperty
from .contracts import CheckedValue, Index, Input, Property, ValueValidationError


def _matches_type(value: JsonValue, expected: Kind) -> bool:
    match expected:
        case "object":
            return isinstance(value, dict)
        case "array":
            return isinstance(value, list)
        case "string":
            return isinstance(value, str)
        case "null":
            return value is None
        case "boolean":
            return isinstance(value, bool)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def check_local(self) -> Self:
        """Read value/schema/path; enforce local constraints without mutation or I/O.

        Match any declared type; absent type does not impose object. Preserve source
        integer semantics: int excluding bool (1.0 fails integer), number excludes bool.
        Check enum/const even without type; empty enum rejects every value.
        Preserve Python equality for enum/const, including nested bool/numeric equality.
        The proposal to distinguish bool from numeric1/0 remains unapproved.
        Apply string lengths/regex only to strings, bounds only to non-bool numbers,
        required keys only to objects and item counts only to arrays. Record success
        only after all local checks. Errors carry fixed code and the input's private path.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("local validation requires input")
        value, schema, path = initial.value, initial.schema, initial.path
        if schema.types is not None:
            candidates = (schema.types,) if isinstance(schema.types, str) else schema.types
            if not any(_matches_type(value, candidate) for candidate in candidates):
                raise ValueValidationError("type", path)
        if schema.enum is not None and value not in schema.enum.values:
            raise ValueValidationError("enum", path)
        if schema.const is not None and value != schema.const.value:
            raise ValueValidationError("const", path)

        if isinstance(value, str):
            if (schema.min_length is not None and len(value) < schema.min_length) or (
                schema.max_length is not None and len(value) > schema.max_length
            ):
                raise ValueValidationError("string_length", path)
            if schema.pattern is not None and re.search(schema.pattern, value) is None:
                raise ValueValidationError("pattern", path)

        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and (
                (schema.minimum is not None and value < schema.minimum)
                or (schema.maximum is not None and value > schema.maximum)
            )
        ):
            raise ValueValidationError("number_bounds", path)

        if (
            isinstance(value, dict)
            and schema.required is not None
            and any(key not in value for key in schema.required)
        ):
            raise ValueValidationError("required", path)

        if isinstance(value, list) and (
            (schema.min_items is not None and len(value) < schema.min_items)
            or (schema.max_items is not None and len(value) > schema.max_items)
        ):
            raise ValueValidationError("array_length", path)

        self.container.local_checked = True
        return self

    def select_children(self) -> Self:
        """Require local_checked; select exact subtree values/schemas in input order.

        Object: explicit property schema wins over additional; False selects a deferred
        rejection for unknown keys. Schema-valued additional validates them; absent/True
        permits without a child. Required keys already passed local checks. An items
        schema applies to every array element; otherwise no children. Scalars have none. Append
        Property or Index to the private path. Empty tuple means completed selection.
        Never synthesize omitted fields, coerce values or share a mutable parent context.
        """
        initial = self.container.input
        if initial is None or self.container.local_checked is None:
            raise RuntimeError("child selection requires input and local admission")
        value, schema, path = initial.value, initial.schema, initial.path
        children: list[Child] = []
        if isinstance(value, dict):
            for key, item in value.items():
                child_schema = schema.properties.get(key) if schema.properties is not None else None
                if child_schema is None:
                    if schema.additional is False:
                        children.append(ForbiddenProperty(path + (Property(key),)))
                        continue
                    if schema.additional is not None and not isinstance(schema.additional, bool):
                        child_schema = schema.additional
                if child_schema is not None:
                    children.append(Input(item, child_schema, path + (Property(key),)))
        elif isinstance(value, list) and schema.items is not None:
            children.extend(
                Input(item, schema.items, path + (Index(index),))
                for index, item in enumerate(value)
            )
        self.container.children = tuple(children)
        return self

    def validate_children(self) -> Self:
        from .run import run

        if self.container.local_checked is None or self.container.children is None:
            raise RuntimeError("recursive validation requires local admission and selection")
        for child in self.container.children:
            if isinstance(child, ForbiddenProperty):
                raise ValueValidationError("additional_property", child.path)
            run(child)
        self.container.children_checked = True
        return self

    def materialize(self) -> CheckedValue:
        """Require local and all child validation; retain original value/schema references.

        No repair/coercion/text policy or domain admission. CheckedValue is not immutable
        JSON: its owner must not mutate value/schema after checking and before consuming.
        Terminal failure never revalidates children or retries a provider operation.
        """
        initial = self.container.input
        if (
            initial is None
            or self.container.local_checked is None
            or self.container.children is None
            or self.container.children_checked is None
        ):
            raise RuntimeError("structured value result requires complete validation")
        return CheckedValue(initial.value, initial.schema)
