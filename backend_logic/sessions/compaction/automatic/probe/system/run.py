from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import SystemProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> SystemProbe:
    """Caller retains the lock and sole draft ownership throughout this prefix."""
    # fmt: off
    return (
        Pipe.get(initial)
            .capture_probe()
                .capture_references()
                    .project_present()
                        .render_system()
                            .materialize()
    )
    # fmt: on
