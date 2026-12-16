from dataclasses import dataclass


@dataclass(frozen=True)
class Input:
    """Raw request path values: `relative` is package-relative (`frontend/...`)."""

    plugin_id: str
    relative: str
