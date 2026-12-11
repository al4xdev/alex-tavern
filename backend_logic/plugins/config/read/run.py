from backend_logic.plugins.space.handle import PluginSpace
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store import request
from backend_logic.storage.files import JsonValue


def run(initial: str, *, spaces: SpaceHost) -> dict[str, JsonValue]:
    """The config of the plugin named `initial` (`{}` before the first write); reads are not
    journaled. StoreError for an invalid id; any valid id is accepted, as in the original."""
    return PluginSpace(spaces, request.plugin_id(initial)).read_config()
