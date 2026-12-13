from backend_logic.commands.contracts import CommandRequest
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

from .pipeline import Pipe


async def run(initial: CommandRequest, *, plugin_id: PluginId) -> dict[str, JsonValue]:
    """The `/convert-character` handler body: request -> source -> model draft -> result.

    Local refusals (preset name, not exactly one source, unreadable card) come before any
    model call. The result is `{preset_name, character: {mind, body}, source_format}`;
    nothing is saved and the session is never read.
    """
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .admit_preset_name()
                .choose_source()
                    .read_source()
    )
    # fmt: on
    await pipe.convert(plugin_id=plugin_id)
    return pipe.materialize()
