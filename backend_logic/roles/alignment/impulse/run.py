from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> Output:
    """Source `Runner._alignment_impulse` (runner.py 4191..4225)."""
    pipe = Pipe.get(initial).check_eligibility()
    await pipe.derive(call=call)
    return pipe.materialize()
