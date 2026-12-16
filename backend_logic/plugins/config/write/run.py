from backend_logic.plugins.space.handle import PluginSpace
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store import request
from backend_logic.plugins.store.contracts import StoreError

from .contracts import Input


def run(initial: Input, *, spaces: SpaceHost) -> None:
    """Replace the plugin's whole config (atomic, journaled as `config.write` access).

    Values are not checked against the declared settings: plugins own their config shape.
    """
    plugin_id = request.plugin_id(initial.plugin_id)
    if not isinstance(initial.document, dict):
        raise StoreError("Plugin config must be a JSON object")
    PluginSpace(spaces, plugin_id).write_config(initial.document)
