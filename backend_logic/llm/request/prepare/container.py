from dataclasses import dataclass, field
from typing import Literal

from ..contracts import Input, PreparedRequest, PromptMessage, SchemaEnvelopeDocument


@dataclass
class Container:
    input: Input | None = field(default=None, repr=False)
    messages: tuple[PromptMessage, ...] | None = field(default=None, repr=False)
    schema_envelope: SchemaEnvelopeDocument | None = field(default=None, repr=False)
    schema_processed: Literal[True] | None = None
    candidate: PreparedRequest | None = field(default=None, repr=False)
    prepared: PreparedRequest | None = field(default=None, repr=False)
    verified: Literal[True] | None = None
