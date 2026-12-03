"""runtime.application PluginFactory over the real plugin host (one per application).

Lives beside plugins.runtime.run so the HTTP composition binds it without importing
storage mechanisms or pipeline internals. `create` is called exactly once, by
runtime.application, with THAT runtime's store/locks; the built host and its hook
adapters are then read by the composition to wire the HTTP dependencies.
"""

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.runtime.application.contracts import Plugins
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.turn.execute.contracts import TurnHooks
from backend_logic.sessions.turn.input.contracts import InputFilter
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry

from ..contracts import PluginId
from .contracts import Input, InstalledPlugin
from .pipeline import PluginHost
from .run import run as build_plugin_host


class PluginHostFactory:
    def __init__(
        self,
        *,
        clock: Clock,
        installed_plugins: tuple[InstalledPlugin, ...],
        experience_order: tuple[PluginId, ...],
    ) -> None:
        self._clock = clock
        self._installed_plugins = installed_plugins
        self._experience_order = experience_order
        self.host: PluginHost | None = None
        self.turn_hooks: TurnHooks | None = None
        self.input_filter: InputFilter | None = None
        self.output_filter: OutputFilter | None = None

    def create(self, *, store: FileStore, locks: LockRegistry) -> Plugins:
        if self.host is not None:
            raise RuntimeError("Plugin host was already created for this application")
        host = build_plugin_host(
            Input(
                store=store,
                locks=locks,
                clock=self._clock,
                plugins=self._installed_plugins,
                experience_order=self._experience_order,
            )
        )
        self.host = host
        self.turn_hooks = host.build_turn_hooks()
        self.input_filter = host.hooks.as_input_filter()
        self.output_filter = host.hooks.as_output_filter()
        return host
