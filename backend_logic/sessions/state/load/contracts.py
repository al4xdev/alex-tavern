from dataclasses import dataclass, field

from backend_logic.storage.files import JsonValue

from ..contracts import SessionState


@dataclass(frozen=True)
class DocumentRead:
    # Source read_json treats missing/null as absence; wrapper distinguishes not read.
    value: JsonValue = field(repr=False)


@dataclass(frozen=True, repr=False)
class Output:
    """Detached private snapshot or absence; no permission to publish it as reader data."""

    state: SessionState | None
