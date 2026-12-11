from backend_logic.plugins.package.contracts import PluginManifest
from backend_logic.storage.files import JsonValue

from .pipeline import Pipe


def run(initial: JsonValue) -> PluginManifest:
    """Decode plugin.json schema_version 2 exactly; raise PackageError on any deviation."""
    # fmt: off
    return (
        Pipe.get(initial)
            .read_document()
                .decode_identity()
                .decode_relations()
                .decode_permissions()
                .decode_injections()
                .decode_extras()
            .materialize()
    )
    # fmt: on
