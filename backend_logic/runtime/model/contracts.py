from dataclasses import dataclass

from backend_logic.llm.call.contracts import Fresh, Observation


@dataclass(frozen=True, repr=False)
class Input:
    # Caller owns session lock and privacy/agency projection; SDK permissions are separate.
    request: Fresh
    observation: Observation
    retries: int
