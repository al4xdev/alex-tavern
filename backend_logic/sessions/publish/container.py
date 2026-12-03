from dataclasses import dataclass, field

from ..compaction.checkpoint.encode.contracts import EncodedCheckpoint
from ..state.encode.contracts import EncodedState
from .contracts import Input, NotAttempted, Phase, WriteEvidence


@dataclass(repr=False)
class Container:
    input: Input | None = None
    state_image: EncodedState | None = None
    checkpoint_image: EncodedCheckpoint | None = None
    phase: Phase = "encoding"
    checkpoint_evidence: WriteEvidence = field(default_factory=NotAttempted)
    state_evidence: WriteEvidence = field(default_factory=NotAttempted)
