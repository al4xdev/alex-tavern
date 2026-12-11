from backend_logic.extensions.scope import ScopeUnavailableError, Slot

from . import runtimes

# One operation reads one language, even if the configuration is replaced while it runs.
_snapshot: Slot[str] = Slot("dev.alex-tavern.language.configured")


def _read() -> str:
    runtime = runtimes.active()
    with runtime.config_lock:
        return runtime.current.active.application.language


def configured() -> str:
    """The configured application language, as the core model calls use it.

    Free text (for example "Portuguese"), already stripped; empty means no language is
    configured and the core adds no language instruction. Inside a session operation the
    first read is kept for the rest of that operation; outside one it is read every time.
    """
    try:
        within = _snapshot.is_set()
    except ScopeUnavailableError:
        return _read()
    if not within:
        _snapshot.set(_read())
    return _snapshot.get()
