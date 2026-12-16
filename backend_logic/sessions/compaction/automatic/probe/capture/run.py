from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import CapturedProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> CapturedProbe:
    """Caller retains the lock and isolated draft; never a fabricated Probe.build."""
    # fmt: off
    return (
        Pipe.get(initial)
            .capture_planning()
                .capture_physical()
                    .select_local_events()
                        .capture_local()
                            .materialize()
    )
    # fmt: on
