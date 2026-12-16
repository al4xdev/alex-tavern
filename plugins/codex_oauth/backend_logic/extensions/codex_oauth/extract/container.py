from dataclasses import dataclass, field

from backend_logic.llm.response.extract.contracts import ProviderContent, UsageDocument
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.storage.files import JsonValue


@dataclass
class Record:
    """One `response.output_item.done` item; arrival order breaks ties without an index."""

    index: int | None
    item_id: str | None
    item: dict[str, JsonValue] = field(repr=False)
    order: int


@dataclass(frozen=True)
class FinalizedPart:
    """A text-done or part-done event: corroborates an item, never supplies text."""

    index: int | None
    item_id: str | None
    content_index: int
    text: str = field(repr=False)


@dataclass
class Container:
    input: Envelope | None = None
    completed: dict[str, JsonValue] | None = None
    ledger: list[Record] = field(default_factory=list)
    parts: list[FinalizedPart] = field(default_factory=list)
    index_ids: dict[int, str] = field(default_factory=dict)
    id_indexes: dict[str, int] = field(default_factory=dict)
    output: list[dict[str, JsonValue]] | None = None
    content: ProviderContent | None = None
    usage: UsageDocument | None = None
    usage_read: bool = False
