from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> Output:
    """Source `Runner._maybe_watcher_recovery` (runner.py 3970..4002)."""
    pipe = Pipe.get(initial).select_rung()
    await pipe.maybe_intervene(call=call)
    return pipe.materialize()
