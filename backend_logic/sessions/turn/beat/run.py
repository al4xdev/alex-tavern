from backend_logic.roles.director.beat.contracts import DirectorBeatProposal, ModelCall

from .contracts import Input
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> DirectorBeatProposal:
    """Source `Runner._director_beat` (runner.py 1982..2055) without its plugin hooks."""
    pipe = Pipe.get(initial).capture_local()
    await pipe.call_director(call=call)
    return pipe.admit().materialize()
