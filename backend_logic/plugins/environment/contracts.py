"""The plugin environment: `python.dependencies` of the active set in one import directory.

Boot appends `<data root>/plugins/environment/` to `sys.path`. The directory is derived from
the active set and keyed by the fingerprint of its sorted requirements: a changed set builds
a new directory beside it and swaps it in, never editing the published one in place.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

ENVIRONMENT_DIRECTORY = "plugins/environment"


class EnvironmentBuildError(RuntimeError):
    """The wheels of the requested set could not be installed; the message is for people."""


class WheelInstaller(Protocol):
    """Installs `requirements` (PEP 508 strings, in activation order) into the empty, existing
    directory `target`; raises EnvironmentBuildError when it cannot. Never called with an
    empty tuple."""

    def install(self, requirements: tuple[str, ...], target: Path) -> None: ...


@dataclass(frozen=True)
class Input:
    """The requirements of a whole activation set, in activation order (duplicates allowed)."""

    requirements: tuple[str, ...]


@dataclass(frozen=True)
class EnvironmentReport:
    """Original wire `{changed, fingerprint, requirements}`: `changed` is False when the
    published directory already matched the fingerprint and nothing was installed."""

    changed: bool
    fingerprint: str
    requirements: tuple[str, ...]
