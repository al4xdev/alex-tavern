from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, Output
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> Output:
    """Source `Runner._ensure_perspective` (runner.py 4128..4190)."""
    pipe = Pipe.get(initial)
    await pipe.ensure_initialized(call=call)
    await pipe.maybe_update_identity(call=call)
    pipe.capture_memory()
    await pipe.maybe_revise_memory(call=call)
    return pipe.materialize()
