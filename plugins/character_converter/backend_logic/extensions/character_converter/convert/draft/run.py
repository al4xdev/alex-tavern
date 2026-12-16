from backend_logic.plugins.contracts import PluginId

from ...contracts import CharacterDraft, Source
from .pipeline import Pipe


async def run(initial: Source, *, plugin_id: PluginId) -> CharacterDraft:
    """Ask the model for a native draft of `initial`, with at most one correction.

    Runs inside the command's operation: the model plugin observes the call as
    `plugin:<plugin_id>` with that operation's session and turn. The model sees only the
    source (quoted as data), never session state. A draft still violating after the
    correction is a `CommandError("unsafe_conversion_result")`; model failures propagate.
    """
    pipe = Pipe.get(initial, plugin_id=plugin_id).prepare_messages()
    (await pipe.ask()).admit().inspect()
    if pipe.container.violations:
        (await pipe.request_correction().ask()).admit().inspect()
    return pipe.materialize()
