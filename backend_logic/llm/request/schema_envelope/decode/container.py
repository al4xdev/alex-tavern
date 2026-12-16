from dataclasses import dataclass

from backend_logic.storage.files import JsonValue

from ....structured.schema.contracts import AdmittedSchema
from ...contracts import SchemaEnvelopeDocument, SchemaResponse


@dataclass(repr=False)
class Container:
    input: JsonValue = None
    received: bool = False
    document: SchemaEnvelopeDocument | None = None
    definition: AdmittedSchema | None = None
    response: SchemaResponse | None = None
