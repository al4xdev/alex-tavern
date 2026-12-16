"""Experience documents, original schema version 1 (`<data root>/experiences/<id>.json`).

Exact keys `{schema_version: 1, id, name, description, image, plugins: [{id, version,
config}]}`. An Experience is an activation set: activating it deactivates every other plugin
and activates its plugins with `order` = array index, writing each plugin's config. A null
version means "the bundled catalog's release, else the newest installed one".
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NewType

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.version import SemVer
from backend_logic.storage.files import JsonValue

EXPERIENCES_DIRECTORY = "experiences"
EXPERIENCE_ASSETS_DIRECTORY = "experiences/assets"

ExperienceId = NewType("ExperienceId", str)

# The original Experience id grammar (the plugin id grammar): ids are file names.
_EXPERIENCE_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")


def parse_experience_id(text: str) -> ExperienceId | None:
    return ExperienceId(text) if _EXPERIENCE_ID.fullmatch(text) else None


class ExperienceError(ValueError):
    """The Experience is unknown, invalid or cannot be activated; the message is for people."""


@dataclass(frozen=True)
class ExperiencePlugin:
    plugin_id: PluginId
    version: SemVer | None
    config: Mapping[str, JsonValue]


@dataclass(frozen=True)
class Experience:
    experience_id: ExperienceId
    name: str
    description: str
    image: str
    plugins: tuple[ExperiencePlugin, ...]

    def document(self) -> dict[str, JsonValue]:
        """The persisted schema version 1 document."""
        plugins: list[JsonValue] = [
            {
                "id": item.plugin_id,
                "version": None if item.version is None else str(item.version),
                "config": dict(item.config),
            }
            for item in self.plugins
        ]
        return {
            "schema_version": 1,
            "id": self.experience_id,
            "name": self.name,
            "description": self.description,
            "image": self.image,
            "plugins": plugins,
        }
