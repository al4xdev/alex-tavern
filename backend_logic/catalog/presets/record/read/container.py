"""Local state for reading one source; caller owns source selection and locking."""

from dataclasses import dataclass

from ...contracts import RecordRead
from .contracts import DocumentRead, Input


@dataclass
class Container:
    input: Input | None = None
    relative_path: str | None = None
    document: DocumentRead | None = None
    decoded: RecordRead | None = None
