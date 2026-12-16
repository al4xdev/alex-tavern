from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> Output:
    """Source `evaluate_event_hazard` + `generate_event_seed` (drive.py 38..120)."""
    pipe = Pipe.get(initial).evaluate()
    await pipe.seed(call=call)
    return pipe.materialize()
