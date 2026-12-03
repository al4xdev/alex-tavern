from .contracts import Input, ModelCall
from .pipeline import Pipe


async def run(initial: Input, *, call: ModelCall) -> list[str]:
    """Generate three scenario-only opening suggestions (`opening_suggest`)."""
    pipe = Pipe.get(initial).build_request()
    await pipe.call_model(call)
    return pipe.read_suggestions().format_openings().materialize()
