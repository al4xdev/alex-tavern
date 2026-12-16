from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> Output:
    """Source `Runner._apply_disposition_feedback` (runner.py 3956..3969)."""
    pipe = Pipe.get(initial)
    await pipe.appraise(call=call)
    pipe.integrate_and_relax()
    return pipe.materialize()
