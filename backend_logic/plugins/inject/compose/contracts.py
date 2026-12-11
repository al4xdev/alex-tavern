import threading
from dataclasses import dataclass
from typing import Protocol

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import ModuleName, OnError


class RunCallable(Protocol):
    """A `run` whose exact type only the compiled workspace (mypy) can see.

    At runtime the composer checks what types cannot: callability, async-ness and parameter
    names and kinds against the original run.
    """

    def __call__(self, *args: object, **kwargs: object) -> object: ...


@dataclass(frozen=True)
class Wrapper:
    """A plugin's `wrap` attribute for one target, as read from its imported module.

    It is unchecked data until composition verifies it is a callable returning a valid run.
    """

    plugin_id: PluginId
    wrap: object
    on_error: OnError


@dataclass(frozen=True)
class Input:
    """`original` is the run attribute being wrapped; `wrappers` go innermost to outermost."""

    target: ModuleName
    original: object
    wrappers: tuple[Wrapper, ...]


class FallbackState:
    """Plugins whose fallback wrappers are bypassed for the rest of this process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bypassed: set[PluginId] = set()

    def is_bypassed(self, plugin_id: PluginId) -> bool:
        with self._lock:
            return plugin_id in self._bypassed

    def bypass(self, plugin_id: PluginId) -> None:
        with self._lock:
            self._bypassed.add(plugin_id)

    def bypassed(self) -> frozenset[PluginId]:
        with self._lock:
            return frozenset(self._bypassed)
