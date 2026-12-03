from copy import deepcopy
from typing import Self

from backend_logic.storage.files import JsonValue

from ..contracts import AdmittedSchema, SchemaDocument
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: AdmittedSchema) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def emit_local(self) -> Self:
        """Serialize admitted local fields into a fresh external object.

        Preserve single/union type forms, const:null, empty enum/required and explicit
        additionalProperties booleans. Omit absent fields, not false/zero/empty values.
        Detach literal enum/const containers; never mutate the admitted input.
        Caller owns input stability and must not mutate it between admission and use.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("local schema encoding requires admitted input")
        # Reserve source positions before recursive fields are filled. Nullable
        # constraints stay explicit null; absent keys are not manufactured.
        document: dict[str, JsonValue] = {}
        for key in initial.keyword_order:
            document[key] = None
        if initial.types is not None:
            document["type"] = (
                initial.types if isinstance(initial.types, str) else list(initial.types)
            )
        if initial.enum is not None:
            document["enum"] = [deepcopy(value) for value in initial.enum.values]
        if initial.const is not None:
            document["const"] = deepcopy(initial.const.value)
        if initial.required is not None:
            document["required"] = list(initial.required)
        if isinstance(initial.additional, bool):
            document["additionalProperties"] = initial.additional
        if initial.min_items is not None:
            document["minItems"] = initial.min_items
        if initial.max_items is not None:
            document["maxItems"] = initial.max_items
        if initial.min_length is not None:
            document["minLength"] = initial.min_length
        if initial.max_length is not None:
            document["maxLength"] = initial.max_length
        if initial.pattern is not None:
            document["pattern"] = initial.pattern
        if initial.minimum is not None:
            document["minimum"] = initial.minimum
        if initial.maximum is not None:
            document["maximum"] = initial.maximum
        if initial.title is not None:
            document["title"] = deepcopy(initial.title.value)
        if initial.description is not None:
            document["description"] = deepcopy(initial.description.value)
        self.container.document = document
        # Re-emission replaces child output, so an earlier completion no longer applies.
        self.container.children_encoded = None
        return self

    def encode_children(self) -> Self:
        from .run import run

        if self.container.input is None or self.container.document is None:
            raise RuntimeError("child schema encoding requires local output")
        if self.container.input.properties is not None:
            self.container.document["properties"] = {
                name: run(child) for name, child in self.container.input.properties.items()
            }
        if self.container.input.items is not None:
            self.container.document["items"] = run(self.container.input.items)
        if self.container.input.additional is not None and not isinstance(
            self.container.input.additional, bool
        ):
            self.container.document["additionalProperties"] = run(self.container.input.additional)
        self.container.children_encoded = True
        return self

    def materialize(self) -> SchemaDocument:
        """Require local and all recursive child output; return only the completed wire object.

        This is a schema document, not a provider envelope or replay body. Re-encoding
        cannot replace replay's exact recorded payload or prove provider support.
        """
        if (
            self.container.input is None
            or self.container.document is None
            or self.container.children_encoded is not True
        ):
            raise RuntimeError("schema encoding requires completed local and child output")
        return SchemaDocument(self.container.document)
