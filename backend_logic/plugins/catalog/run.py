from pathlib import Path

from .contracts import Catalog
from .experiences.run import run as read_experiences
from .plugins.run import run as read_plugins


def run(initial: Path) -> Catalog:
    """The whole bundled catalog at the absolute root `initial`; packs every source."""
    return Catalog(releases=read_plugins(initial), experiences=read_experiences(initial))
