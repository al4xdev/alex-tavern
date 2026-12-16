from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> Output:
    """Source `Runner._audit_turn_for_watcher` (runner.py 3940..3955)."""
    pipe = Pipe.get(initial)
    await pipe.audit(call=call)
    return pipe.materialize()
