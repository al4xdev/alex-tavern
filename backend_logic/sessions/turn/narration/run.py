from backend_logic.roles.prose.render.contracts import ModelCall

from .contracts import Input, Output, PreparePerspective
from .pipeline import Pipe


async def run(
    initial: Input,
    *,
    call: ModelCall,
    prepare_perspective: PreparePerspective | None = None,
) -> Output:
    """Source `Runner._render_and_prepare` + `_narration_clusters` (runner.py 2256..2407)."""
    pipe = Pipe.get(initial).plan_clusters()
    await pipe.render_and_prepare(call=call, prepare_perspective=prepare_perspective)
    return pipe.materialize()
