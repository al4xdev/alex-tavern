from dataclasses import dataclass

from ...state.contracts import SessionId
from ..prepare.contracts import Compacted, Report
from ..prepare.request.contracts import Settings


@dataclass(frozen=True)
class Input:
    """One `compact_session` request; settings are captured by the caller before the lock."""

    session_id: SessionId
    settings: Settings


type Output = Report | Compacted
