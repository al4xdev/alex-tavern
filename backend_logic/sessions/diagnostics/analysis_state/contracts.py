from dataclasses import dataclass

from ...state.contracts import SessionId
from ...state.encode.contracts import EncodedState


@dataclass(frozen=True)
class Input:
    session_id: SessionId


@dataclass(frozen=True, repr=False)
class Output:
    """PROTECTED canonical state for owner tools, including private minds/thoughts.

    Never a viewer/reader projection, model context or presentation-filtered payload.
    """

    encoded: EncodedState
