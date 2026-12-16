from dataclasses import dataclass

from fastapi import APIRouter

from backend_logic.plugins.contracts import PluginId


@dataclass(frozen=True)
class PluginRouter:
    """One plugin's HTTP router, mounted at `/plugins/<plugin_id>`.

    Paths whose first segment is a platform route (`config`, `observe`, `assets`,
    `activate`, `deactivate`, `installations`) are refused at mount time.
    """

    plugin_id: PluginId
    router: APIRouter
