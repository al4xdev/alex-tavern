from typing import Self

from backend_logic.storage.files import JsonValue

from ....structured.schema.decode.run import run as decode_definition
from ...contracts import (
    JsonSchema,
    JsonSchemaEnvelope,
    SchemaDefinitionSlot,
    SchemaEnvelopeDocument,
    SchemaEnvelopeField,
    SchemaExtensionField,
    SchemaName,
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
    def get(cls, initial: JsonValue) -> Self:
        pipe = cls()
        pipe.container.input = initial
        pipe.container.received = True
        return pipe

    def admit_envelope(self) -> Self:
        """Require outer object with object-valued schema, snapshot complete finite wire JSON.

        Preserve order, missing/null name, strict absent/false/true/null, arbitrary outer
        extensions. No name/strict coercion, defaults, keyword checks outside inner schema,
        provider capability lookup, metadata emission or I/O. Fixed SchemaEnvelopeError
        for outer/JSON shape failure. Shared request.json_snapshot, no duplicated walker.
        """
        if not self.container.received:
            raise RuntimeError("Schema envelope admission requires input")
        try:
            document = snapshot(self.container.input)
        except JsonSnapshotError:
            raise SchemaEnvelopeError() from None
        if not isinstance(document, dict) or not isinstance(document.get("schema"), dict):
            raise SchemaEnvelopeError()
        self.container.document = SchemaEnvelopeDocument(document)
        return self

    def decode_definition(self) -> Self:
        if self.container.document is None:
            raise RuntimeError("Schema definition requires admitted envelope")
        # Existing definition errors remain precise; no generation before admission.
        self.container.definition = decode_definition(self.container.document["schema"])
        return self

    def classify(self) -> Self:
        """Only ordered name/schema keys + str name -> actual canonical JsonSchema.

        Other admitted envelopes -> JsonSchemaEnvelope(definition, ordered fields).
        Schema key becomes SchemaDefinitionSlot; name/strict explicit field records;
        all remaining keys SchemaExtensionField. Exactly one definition, no raw second
        definition or fabricated SchemaName for absent/null/nontext names. Local semantic
        validation uses the admitted definition, not native envelope flags/extensions.
        """
        document, definition = self.container.document, self.container.definition
        if document is None or definition is None:
            raise RuntimeError("Schema classification requires envelope and admitted definition")
        name = document.get("name")
        if tuple(document) == ("name", "schema") and isinstance(name, str):
            self.container.response = JsonSchema(SchemaName(name), definition)
        else:
            fields: list[SchemaEnvelopeField] = []
            for key, value in document.items():
                if key == "schema":
                    fields.append(SchemaDefinitionSlot())
                elif key == "name":
                    fields.append(SchemaNameField(value))
                elif key == "strict":
                    fields.append(SchemaStrictField(value))
                else:
                    fields.append(SchemaExtensionField(key, value))
            self.container.response = JsonSchemaEnvelope(definition, tuple(fields))
        return self

    def materialize(self) -> SchemaResponse:
        if self.container.response is None:
            raise RuntimeError("Schema envelope requires classified response")
        return self.container.response
