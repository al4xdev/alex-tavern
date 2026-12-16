from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, Output, RoteiroDecisionSink
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    call: ModelCall,
    on_decision: RoteiroDecisionSink | None = None,
) -> Output:
    """Source `Runner._maintain_roteiro` (4003..4037) and `_finalize_planning` (2766..2797)."""
    pipe = Pipe.get(initial)
    await pipe.plan(call=call, on_decision=on_decision)
    return pipe.materialize()
