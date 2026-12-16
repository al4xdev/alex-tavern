from copy import deepcopy

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.catalog.scenarios.builtin.read import run as reading_builtin_scenario
from backend_logic.catalog.scenarios.builtin.read.contracts import Input as BuiltinScenarioInput
from backend_logic.catalog.scenarios.contracts import ScenarioDefinition
from backend_logic.catalog.scenarios.defaults import run as loading_default_scenario
from backend_logic.catalog.scenarios.defaults.contracts import Input as DefaultScenarioInput
from backend_logic.catalog.scenarios.read import run as reading_user_scenario
from backend_logic.catalog.scenarios.read.contracts import Input as UserScenarioInput
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.world.scene.contracts import Scene

from ..cast import character_from_preset, presence_entries
from ..contracts import Input, PresetReader, ScenarioNotFoundError, Setup


async def _load_named_scenario(
    name: str, *, store: FileStore, locks: LockRegistry, assets: FileStore
) -> ScenarioDefinition:
    """Ref store/scenarios.load_scenario: user scenario first, then the builtin."""
    try:
        return (
            await reading_user_scenario.run(UserScenarioInput(name), store=store, locks=locks)
        ).definition
    except FileNotFoundError:
        pass
    try:
        return reading_builtin_scenario.run(BuiltinScenarioInput(name), assets=assets).definition
    except FileNotFoundError:
        raise ScenarioNotFoundError(name) from None


async def run(
    initial: Input,
    *,
    store: FileStore,
    locks: LockRegistry,
    assets: FileStore,
    presets: PresetReader,
) -> Setup:
    """Ref main.py start_session 507-603: fill request omissions from its scenario.

    A named scenario is a user scenario falling back to an immutable builtin; a
    request with neither characters nor scene uses the first builtin. No I/O
    beyond those reads and preset lookups; nothing is persisted here. The returned
    Setup is what the session draft is built from, so a wrapper of this run sees and
    may change the resolved configuration before any session exists.
    """
    scenario: ScenarioDefinition | None = None
    if initial.scenario_name:
        scenario = await _load_named_scenario(
            initial.scenario_name, store=store, locks=locks, assets=assets
        )
    if scenario is None and not initial.characters and initial.scene is None:
        try:
            scenario = loading_default_scenario.run(
                DefaultScenarioInput(None), assets=assets
            ).definition
        except LookupError:
            # Ref `if defaults:` - no builtin leaves the runner defaults to decide.
            scenario = None

    characters: dict[ActorId, Character] = {}
    if initial.characters:
        characters = deepcopy(initial.characters)
    elif scenario is not None:
        if not scenario.character_preset_ids:
            raise ValueError("Scenario must link at least one character preset.")
        for raw_cid, raw_preset in scenario.character_preset_ids.items():
            preset = await presets.read(PresetName(raw_preset))
            if preset is None:
                raise ValueError(f"Scenario character preset '{raw_preset}' was not found.")
            characters[ActorId(raw_cid)] = character_from_preset(preset.character)

    scene: Scene | None = None
    if initial.scene is not None:
        scene = deepcopy(initial.scene)
    elif scenario is not None and scenario.scene is not None:
        # Unlike Runner.start_session's own fallback, the route keeps zones and
        # positions of the scenario scene (ref main.py:563-572).
        authored = scenario.scene
        scene = Scene(
            location=authored.location,
            time_of_day=authored.time_of_day,
            present_characters=presence_entries(authored.present_characters),
            physical_facts=dict(authored.physical_facts),
            zones={zone: list(targets) for zone, targets in (authored.zones or {}).items()},
            positions={ActorId(cid): zone for cid, zone in (authored.positions or {}).items()},
        )

    directives = ""
    if initial.narrator_directives is not None:
        directives = initial.narrator_directives
    elif scenario is not None and scenario.narrator_directives is not None:
        directives = scenario.narrator_directives

    controlled_id: ActorId | None = None
    if initial.controlled_character_id:
        controlled_id = initial.controlled_character_id
    elif scenario is not None and scenario.controlled_character_id is not None:
        controlled_id = ActorId(scenario.controlled_character_id)

    preset_ids: dict[ActorId, PresetName] = (
        dict(initial.character_preset_ids)
        if initial.character_preset_ids
        else (
            {ActorId(cid): PresetName(name) for cid, name in scenario.character_preset_ids.items()}
            if scenario is not None
            else {}
        )
    )
    manifest = deepcopy(initial.physical_entities)
    if manifest is None and scenario is not None:
        manifest = deepcopy(scenario.physical_entities)

    return Setup(
        characters=characters or None,
        scene=scene,
        controlled_character_id=controlled_id,
        narrator_directives=directives,
        character_preset_ids=preset_ids,
        scenario_source_id=initial.scenario_name or "",
        physical_entities=manifest,
    )
