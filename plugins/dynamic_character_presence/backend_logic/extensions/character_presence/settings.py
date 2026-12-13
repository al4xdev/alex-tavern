from backend_logic.plugins.space import run as space

from .contracts import PLUGIN_ID, SETTING


def narrator_may_change_presence() -> bool:
    """The Plugin Center setting, read from this plugin's config on every beat.

    Boot writes the declared default (`true`) when the key is missing, so a missing key
    reads as that declared default. A non-boolean value is a corrupt config: refused.
    """
    value = space.run(PLUGIN_ID).read_config().get(SETTING, True)
    if not isinstance(value, bool):
        raise ValueError(f"{SETTING} must be a boolean")
    return value
