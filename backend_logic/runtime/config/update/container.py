from dataclasses import dataclass, field

from backend_logic.storage.files import JsonValue, WriteReceipt

from ..load.contracts import Output as Loaded
from ..save.contracts import Output as Saved
from .contracts import CompletedStage, Stage
from .merge.contracts import UpdateCandidate


@dataclass
class Container:
    input: dict[str, JsonValue] | None = field(default=None, repr=False)
    loaded: Loaded | None = field(default=None, repr=False)
    candidate: UpdateCandidate | None = field(default=None, repr=False)
    saved: Saved | None = field(default=None, repr=False)
    stage: Stage | None = None
    completed: CompletedStage | None = None
    creation_receipt: WriteReceipt | None = None
    replacement_receipt: WriteReceipt | None = None
