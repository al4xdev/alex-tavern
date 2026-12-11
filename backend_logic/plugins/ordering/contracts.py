from collections.abc import Mapping
from dataclasses import dataclass

from backend_logic.plugins.contracts import Exclusion, PluginId
from backend_logic.plugins.package.contracts import PluginManifest


@dataclass(frozen=True)
class Candidate:
    """An admitted active plugin; `rank` is its activation (Experience) order, lower first."""

    manifest: PluginManifest
    rank: int


@dataclass(frozen=True)
class Input:
    """Candidates have distinct plugin ids (one activation pointer per id).

    `disabled` are active plugins already disabled for this boot before ordering (an invalid
    package, a boot blame); they are not candidates, and plugins requiring them are excluded
    as `excluded_requirement` rather than reported as missing.
    """

    candidates: tuple[Candidate, ...]
    disabled: frozenset[PluginId]


@dataclass(frozen=True)
class Output:
    """`ordered` is plan order (requirements first); every candidate is in exactly one field."""

    ordered: tuple[PluginId, ...]
    excluded: Mapping[PluginId, Exclusion]
