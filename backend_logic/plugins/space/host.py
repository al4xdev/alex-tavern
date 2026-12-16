"""The process-wide owner of plugin spaces, set once by boot.

Plugin code has no core parameter that could carry its space, so the platform keeps exactly
one host per process (as injection itself is process-wide). It holds no domain state: only
the data root, the journal sink and one re-entrant lock per plugin id.
"""

import threading
from contextlib import AbstractContextManager

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.journal.sink import JournalSink

from .contracts import SpaceNotConfiguredError, SpaceSetup


class SpaceHost:
    def __init__(self, setup: SpaceSetup) -> None:
        if not setup.data_root.is_absolute():
            raise ValueError("plugin spaces require an absolute data root")
        self.setup = setup
        self.journal = JournalSink(setup.data_root)
        self._guard = threading.Lock()
        # Locks live for the process: evicting one could let two holders overlap.
        self._locks: dict[PluginId, AbstractContextManager[bool]] = {}

    def lock(self, plugin_id: PluginId) -> AbstractContextManager[bool]:
        """Re-entrant (threading), so a plugin can nest config updates inside its own lock."""
        with self._guard:
            lock = self._locks.get(plugin_id)
            if lock is None:
                lock = threading.RLock()
                self._locks[plugin_id] = lock
            return lock


_slot_guard = threading.Lock()
_slot: list[SpaceHost] = []


def install(setup: SpaceSetup) -> SpaceHost:
    """Set the host; repeating the same setup is a no-op, a different one is refused."""
    with _slot_guard:
        if _slot:
            if _slot[0].setup != setup:
                raise SpaceNotConfiguredError(
                    "plugin spaces are already configured for another data root"
                )
            return _slot[0]
        host = SpaceHost(setup)
        _slot.append(host)
        return host


def current() -> SpaceHost:
    with _slot_guard:
        if not _slot:
            raise SpaceNotConfiguredError("plugin spaces are configured by the plugin boot")
        return _slot[0]
