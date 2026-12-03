"""Opaque external plugin documents at the persistence/SDK namespace boundary only.

Core does not know extension-owned schemas. Each plugin must decode its own namespace
to its concrete records before domain work. Known core state must NOT be put here.
This type grants neither namespace access nor permission to expose data to a model.
"""

from dataclasses import dataclass

from backend_logic.storage.files import JsonValue


@dataclass(repr=False)
class PluginDocuments:
    by_plugin: dict[str, JsonValue]
