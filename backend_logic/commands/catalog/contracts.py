from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId

from ..contracts import Command


@dataclass(frozen=True)
class Rejection:
    """Every command of `plugin_id` is left out of the catalog; `message` names the rule.

    As in the source, where a refused registration failed the plugin's setup, one invalid
    command rejects all commands of its plugin rather than a partial set.
    """

    plugin_id: PluginId
    message: str


@dataclass(frozen=True)
class Catalog:
    """Admitted commands, sorted by name; names and alias tokens are unique among them and
    never reserved. Rejections are reported, not raised, so one plugin cannot take the
    command palette of every other plugin down."""

    commands: tuple[Command, ...]
    rejected: tuple[Rejection, ...]

    def find(self, name: str) -> Command | None:
        """Exact canonical name; aliases are a browser autocomplete concern (as in source)."""
        for command in self.commands:
            if command.descriptor.name == name:
                return command
        return None
