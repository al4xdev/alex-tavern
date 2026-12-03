from dataclasses import dataclass

from ....structured.schema.contracts import SchemaDocument
from ...contracts import SchemaEnvelopeDocument, SchemaResponse


@dataclass(repr=False)
class Container:
    input: SchemaResponse | None = None
    definition: SchemaDocument | None = None
    document: SchemaEnvelopeDocument | None = None
