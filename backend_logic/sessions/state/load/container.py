from dataclasses import dataclass

from ..contracts import SessionId
from .contracts import DocumentRead, Output


@dataclass(repr=False)
class Container:
    input: SessionId | None = None
    document: DocumentRead | None = None
    output: Output | None = None
