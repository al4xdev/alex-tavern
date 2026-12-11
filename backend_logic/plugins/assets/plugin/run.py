from pathlib import Path

from backend_logic.plugins.assets.confine import confined_file
from backend_logic.plugins.boot.contracts import LoadedPlugin

from .contracts import Input


def run(initial: Input, *, loaded: tuple[LoadedPlugin, ...]) -> Path | None:
    """A file of the `frontend/` tree of a plugin this process loaded at boot, or None.

    Only the browser part of a package is served: manifests and Python sources are not
    browser assets. Packages installed or activated after boot are not served until restart.
    """
    plugin = next(
        (item for item in loaded if item.package.manifest.plugin_id == initial.plugin_id), None
    )
    if plugin is None or not initial.relative.startswith("frontend/"):
        return None
    return confined_file(
        plugin.package.root / "frontend", initial.relative.removeprefix("frontend/")
    )
