"""Authored setup contracts from main.py, not materialized state or model context.

These owner-facing values may contain private priors and control ownership.
Never send the complete ScenarioDefinition to a model or use it as a viewer projection.
"""

from dataclasses import dataclass, field

from backend_logic.world.physical.contracts import PhysicalDimension, PhysicalKind

from ..characters.contracts import CharacterDefinition


@dataclass
class SceneDefinition:
    location: str = ""
    time_of_day: str = ""
    present_characters: list[str] = field(default_factory=list)
    physical_facts: dict[str, str] = field(default_factory=dict)
    # None: the author wrote no zone graph / placements (the document omits the key,
    # ref returns the scenario file verbatim); {} is an authored empty graph. Both
    # resolve to an empty graph in a session; only the document keeps the difference.
    zones: dict[str, list[str]] | None = None
    positions: dict[str, str] | None = None


@dataclass
class PhysicalEntityDefinition:
    """Authored manifest item, deliberately without accepted-state provenance."""

    entity_id: str
    key: str
    kind: PhysicalKind
    scene_key: str | None
    dimensions: dict[PhysicalDimension, str]


@dataclass
class ScenarioDefinition:
    """Authoring omissions remain explicit; resolution into a session is another process."""

    controlled_character_id: str | None = None
    characters: dict[str, CharacterDefinition] | None = None
    scene: SceneDefinition | None = None
    narrator_directives: str | None = None
    scenario_name: str | None = None
    character_preset_ids: dict[str, str] = field(default_factory=dict)
    physical_entities: list[PhysicalEntityDefinition] | None = None
