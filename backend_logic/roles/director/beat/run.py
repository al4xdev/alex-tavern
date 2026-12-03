from .contracts import DirectorBeatProposal, Input, ModelCall
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> DirectorBeatProposal:
    """Source `narrator.narrate` (agents/narrator.py 752..998)."""
    pipe = Pipe.get(initial).prepare_prompt()
    await pipe.call_model(call=call)
    return pipe.decode_and_admit().materialize()
