from backend_logic.plugins.contracts import PluginId

from .handle import PluginSpace
from .host import current


def run(plugin_id: PluginId) -> PluginSpace:
    """The space of `plugin_id` in this process; SpaceNotConfiguredError before boot."""
    return PluginSpace(current(), plugin_id)
