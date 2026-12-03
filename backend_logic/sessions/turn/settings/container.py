from dataclasses import dataclass, field

from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.sessions.turn.execute.contracts import TurnSettings


@dataclass
class Container:
    input: ActiveConfiguration | None = field(default=None, repr=False)
    settings: TurnSettings | None = None
