import re
from dataclasses import dataclass
from typing import Literal, NewType

PluginId = NewType("PluginId", str)

# The plugin id grammar of plugins2.md section 2. Ids are also file and directory names under
# the data root (`plugins/started/<id>.json`, `plugins/cached/<id>/...`), so they never
# contain a path separator.
_PLUGIN_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")


def parse_plugin_id(text: str) -> PluginId | None:
    """The id when `text` follows the plugin id grammar exactly; None otherwise."""
    return PluginId(text) if _PLUGIN_ID.fullmatch(text) else None


# Every reason the platform may disable an active plugin for one boot. Ordering, planning and
# boot all report exclusions in this vocabulary so the HTTP status and the journal agree.
type ExclusionKind = Literal[
    "invalid_pointer",
    "invalid_package",
    "missing_requirement",
    "incompatible_requirement",
    "excluded_requirement",
    "dependency_cycle",
    "duplicate_namespace",
    "invalid_target",
    "conflict",
    "already_imported",
    "boot_blame",
]


@dataclass(frozen=True)
class Exclusion:
    """Why a plugin is disabled for this boot; `message` is for people and carries no secrets."""

    kind: ExclusionKind
    message: str
