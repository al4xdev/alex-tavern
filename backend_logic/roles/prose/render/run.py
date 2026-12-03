from .contracts import Input, ModelCall
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> str:
    """Source `prose.render_narration` (agents/prose.py 513..574)."""
    pipe = Pipe.get(initial).build_request()
    await pipe.call_with_repetition_guard(call=call)
    return pipe.sanitize_output().materialize()
