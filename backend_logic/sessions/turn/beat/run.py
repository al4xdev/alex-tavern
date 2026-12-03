from backend_logic.roles.director.beat.contracts import DirectorBeatProposal, ModelCall

from .contracts import (
    Input,
    NarratorCallHook,
    NarratorContextHook,
    NarratorOutputHook,
    NarratorSchemaHook,
)
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    call: ModelCall,
    on_context: NarratorContextHook | None = None,
    on_schema: NarratorSchemaHook | None = None,
    on_call: NarratorCallHook | None = None,
    on_output: NarratorOutputHook | None = None,
) -> DirectorBeatProposal:
    """Source `Runner._director_beat` (runner.py 1982..2055)."""
    pipe = Pipe.get(initial)
    await pipe.collect_context(on_context=on_context)
    await pipe.collect_schema(on_schema=on_schema)
    await pipe.call_director(call=call, on_call=on_call)
    await pipe.filter_and_validate_output(on_output=on_output)
    return pipe.materialize()
