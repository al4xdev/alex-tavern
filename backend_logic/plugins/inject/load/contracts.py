from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId


@dataclass(frozen=True)
class Imported:
    modules: tuple[str, ...]


@dataclass(frozen=True)
class ImportBlamed:
    """An eager import raised; the process is no longer safe to serve and must restart.

    `location` is the blamed plugin file and line (package-relative) when a frame of plugin
    code was found; otherwise every plugin injecting into the failing module is blamed, so
    `blamed` is never empty. `message` is the exception's summary line (the wrap contract
    violation for a rejected wrapper), the same evidence the original journal recorded.
    """

    module: str
    blamed: tuple[PluginId, ...]
    error_type: str
    location: str | None
    message: str


type Output = Imported | ImportBlamed
