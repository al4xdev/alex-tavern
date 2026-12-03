from dataclasses import dataclass, field


@dataclass(frozen=True)
class EncodedState:
    # Serialized external representation, not a substitute for the typed domain state.
    data: bytes = field(repr=False)
