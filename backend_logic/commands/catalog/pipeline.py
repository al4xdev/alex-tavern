from dataclasses import replace
from typing import Self

from backend_logic.plugins.contracts import PluginId

from ..contracts import RESERVED_NAMES, Command
from ..registry import run as registering
from .container import Container
from .contracts import Catalog, Rejection
from .descriptor import run as admitting_descriptor
from .descriptor.contracts import DescriptorError
from .descriptor.contracts import Input as DescriptorInput
from .namespace import namespace_token


def _by_name(command: Command) -> str:
    return command.descriptor.name


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls) -> Self:
        return cls()

    def collect(self) -> Self:
        self.container.collected = registering.run()
        return self

    def admit(self) -> Self:
        """Plugins in first-contribution order (plan order); the first owner of a name wins.

        Each plugin is all-or-nothing: an invalid descriptor, a reserved name or a name an
        earlier plugin owns rejects every command of that plugin.
        """
        collected = self.container.collected
        if collected is None:
            raise RuntimeError("admission requires the collected registry")
        groups: dict[PluginId, list[Command]] = {}
        for command in collected:
            groups.setdefault(command.plugin_id, []).append(command)
        owners: dict[str, str] = dict.fromkeys(RESERVED_NAMES, "Alex Tavern")
        for plugin_id, commands in groups.items():
            claimed: dict[str, str] = {}
            admitted: list[Command] = []
            try:
                for command in commands:
                    descriptor = admitting_descriptor.run(
                        DescriptorInput(command.descriptor, plugin_id)
                    )
                    names = {descriptor.name} | {
                        namespace_token(alias)
                        for alias in (*descriptor.aliases.en, *descriptor.aliases.pt_br)
                    }
                    for name in sorted(names):
                        owner = owners.get(name) or claimed.get(name)
                        if owner is not None:
                            raise DescriptorError(
                                f"command name or alias /{name} is already reserved by {owner}"
                            )
                        claimed[name] = plugin_id
                    admitted.append(replace(command, descriptor=descriptor))
            except DescriptorError as error:
                self.container.rejected.append(Rejection(plugin_id, str(error)))
                continue
            owners.update(claimed)
            self.container.admitted.extend(admitted)
        self.container.admission_done = True
        return self

    def materialize(self) -> Catalog:
        if not self.container.admission_done:
            raise RuntimeError("catalog admission is incomplete")
        return Catalog(
            tuple(sorted(self.container.admitted, key=_by_name)),
            tuple(self.container.rejected),
        )
