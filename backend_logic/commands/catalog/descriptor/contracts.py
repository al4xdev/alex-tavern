from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId

from ...contracts import Descriptor


@dataclass(frozen=True)
class Input:
    """One contributed descriptor and the plugin that contributed it (owns its namespace)."""

    descriptor: Descriptor
    plugin_id: PluginId


class DescriptorError(ValueError):
    """The descriptor breaks a schema-v2 value rule; the message names the rule, not data."""
