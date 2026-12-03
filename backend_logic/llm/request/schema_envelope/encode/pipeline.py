from typing import Self

from backend_logic.storage.files import JsonValue

from ....structured.schema.encode.run import run as encode_definition
from ...contracts import (
    JsonSchema,
    JsonSchemaEnvelope,
    SchemaDefinitionSlot,
    SchemaEnvelopeDocument,
    SchemaExtensionField,
    SchemaNameField,
    SchemaResponse,
    SchemaStrictField,
)
from ...json_snapshot import JsonSnapshotError, snapshot
from ..contracts import SchemaEnvelopeError
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: SchemaResponse) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode_definition(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("Schema encoding requires response")
        self.container.definition = encode_definition(self.container.input.definition)
        return self

    def assemble(self) -> Self:
        """Canonical JsonSchema -> ordered name/schema; envelope -> exact ordered fields.

        Require one definition slot, unique keys and reserved name/schema/strict excluded
        from ExtensionField. Name/strict values remain arbitrary finite wire JSON, never
        synthesized/coerced. Insert sole encoded definition at slot. Snapshot entire
        envelope with shared JSON utility, retaining alias/order semantics, not input refs.
        Invalid wire/field layout raises fixed SchemaEnvelopeError, without remote claims.
        """
        initial, definition = self.container.input, self.container.definition
        if initial is None or definition is None:
            raise RuntimeError("Schema assembly requires response and encoded definition")
        document: dict[str, JsonValue] = {}
        if isinstance(initial, JsonSchema):
            if not isinstance(initial.name, str):
                raise SchemaEnvelopeError()
            document = {"name": initial.name, "schema": definition}
        elif isinstance(initial, JsonSchemaEnvelope):
            if not isinstance(initial.fields, tuple):
                raise SchemaEnvelopeError()
            for item in initial.fields:
                value: JsonValue
                if isinstance(item, SchemaDefinitionSlot):
                    key, value = "schema", definition
                elif isinstance(item, SchemaNameField):
                    key, value = "name", item.value
                elif isinstance(item, SchemaStrictField):
                    key, value = "strict", item.value
                elif isinstance(item, SchemaExtensionField):
                    key, value = item.name, item.value
                    if not isinstance(key, str) or key in ("name", "schema", "strict"):
                        raise SchemaEnvelopeError()
                else:
                    raise SchemaEnvelopeError()
                if key in document:
                    raise SchemaEnvelopeError()
                document[key] = value
            if "schema" not in document:
                raise SchemaEnvelopeError()
        else:
            raise SchemaEnvelopeError()
        try:
            owned = snapshot(document)
        except JsonSnapshotError:
            raise SchemaEnvelopeError() from None
        if not isinstance(owned, dict):
            raise SchemaEnvelopeError()
        self.container.document = SchemaEnvelopeDocument(owned)
        return self

    def materialize(self) -> SchemaEnvelopeDocument:
        if self.container.document is None:
            raise RuntimeError("Schema envelope encoding requires assembled document")
        return self.container.document
