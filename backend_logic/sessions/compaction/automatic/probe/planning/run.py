from backend_logic.sessions.turn.draft.contracts import InputDraft

from .contracts import PlannedProbe
from .pipeline import Pipe


def run(initial: InputDraft) -> PlannedProbe:
    """Caller owns lock and preflight draft from draft.run(DraftInput(prepared, None)).

    Read-only planning only: no config reads, new checkpoint, revision advance,
    publication, message construction, estimation or model execution.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .select_actor()
                .select_front()
                    .capture_planning()
                        .materialize()
    )
    # fmt: on
