from backend_logic.roles.character.act.contracts import ModelCall

from .contracts import Input, SuggestedMove
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> list[SuggestedMove]:
    """Source `src/agents/suggest.py` `suggest_moves` (lines 67..151)."""
    pipe = Pipe.get(initial).build_messages()
    await pipe.invoke(call=call)
    return pipe.materialize()
