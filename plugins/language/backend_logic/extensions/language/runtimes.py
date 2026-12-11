"""The application runtime this process serves, recorded by this plugin's application wrap.

The supported deployment runs one application per process; an operation cannot tell which
of several concurrently open runtimes it belongs to, so `active()` refuses rather than
guess. The record is process-wide because request handlers do not run in the context the
application lifetime was entered in.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from backend_logic.runtime.application.contracts import RuntimeState

from .contracts import LanguageUnavailableError

_serving: list[RuntimeState] = []


@contextmanager
def serving(runtime: RuntimeState) -> Iterator[None]:
    _serving.append(runtime)
    try:
        yield
    finally:
        _serving.remove(runtime)


def active() -> RuntimeState:
    if len(_serving) != 1:
        raise LanguageUnavailableError(
            f"the configured language needs exactly one serving application, found {len(_serving)}"
        )
    return _serving[0]
