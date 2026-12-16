"""The one OAuth manager of this process, shared by the provider and the HTTP router.

The provider (registered through the built-in providers seam) and the router (through the
router seam) are produced by separate core runs that carry no plugin parameter, so they meet
here. One manager per credential file is a correctness requirement, not a cache: two owners
of the same rotating grant could each consume the refresh token. The manager is created on
first use from this plugin's storage space (configured by the plugin boot) and dropped by
`close()`, which the router's lifespan calls at shutdown; a later use loads it again.
"""

from pathlib import Path

from backend_logic.plugins.space import run as space

from .contracts import PLUGIN_ID
from .oauth.manager import OAuthManager

_managers: dict[Path, OAuthManager] = {}


def current() -> OAuthManager:
    """SpaceNotConfiguredError when no plugin boot configured spaces in this process."""
    path = space.run(PLUGIN_ID).storage_root() / "oauth.json"
    manager = _managers.get(path)
    if manager is None:
        manager = OAuthManager(path)
        _managers[path] = manager
    return manager


async def close() -> None:
    """Stop pending authorization of every manager; persisted grants stay."""
    while _managers:
        _, manager = _managers.popitem()
        await manager.close()
