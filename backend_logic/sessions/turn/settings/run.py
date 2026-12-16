from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.sessions.turn.execute.contracts import TurnSettings

from .pipeline import Pipe


def run(initial: ActiveConfiguration) -> TurnSettings:
    # fmt: off
    return (
        Pipe.get(initial)
            .project()
                .materialize()
    )
    # fmt: on
