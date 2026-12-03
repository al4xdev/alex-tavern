from collections.abc import Callable
from copy import deepcopy
from typing import Literal, Self

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.catalog.scenarios.builtin.read import run as reading_builtin_scenario
from backend_logic.catalog.scenarios.builtin.read.contracts import Input as BuiltinScenarioInput
from backend_logic.catalog.scenarios.contracts import ScenarioDefinition
from backend_logic.catalog.scenarios.defaults import run as loading_default_scenario
from backend_logic.catalog.scenarios.defaults.contracts import Input as DefaultScenarioInput
from backend_logic.catalog.scenarios.read import run as reading_user_scenario
from backend_logic.catalog.scenarios.read.contracts import Input as UserScenarioInput
from backend_logic.conversation.ontology import run as scanning_ontology
from backend_logic.conversation.ontology.contracts import Input as OntologyInput
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.disposition import Dispositions
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.physical.admit import run as admitting_physical
from backend_logic.world.physical.admit.contracts import Input as PhysicalAdmitInput
from backend_logic.world.physical.bootstrap import run as bootstrapping_physical
from backend_logic.world.physical.bootstrap.contracts import Input as BootstrapInput
from backend_logic.world.scene.contracts import Scene
from backend_logic.world.scene.presence import run as admitting_presence
from backend_logic.world.scene.presence.contracts import Input as PresenceInput

from ..publish import run as publishing
from ..publish.contracts import Input as PublishInput
from ..state.admit import run as admitting_state
from ..state.admit.contracts import Input as StateAdmitInput
from ..state.contracts import ControlOwnership, SessionId, SessionState
from ..state.extensions import PluginDocuments
from ..state.history import InputHistory, WatcherState
from ..state.schema import SESSION_SCHEMA_VERSION
from .container import Container, Stage
from .contracts import (
    AfterCommitHook,
    BeforeCommitHook,
    ContractWarningLog,
    ContractWarningRecord,
    Input,
    PresetReader,
    ScenarioNotFoundError,
    SessionStartHook,
    Setup,
)


def _character_from_preset(view_character: object) -> Character:
    from backend_logic.catalog.characters.contracts import CharacterDefinition

    if not isinstance(view_character, CharacterDefinition):
        raise RuntimeError("Preset view must supply CharacterDefinition")
    return Character(
        mind=Mind(
            name=view_character.mind.name,
            personality=view_character.mind.personality,
            knowledge=list(view_character.mind.knowledge),
            current_mood=view_character.mind.current_mood,
        ),
        body=Body(
            name=view_character.body.name,
            physical_description=view_character.body.physical_description,
            outfit=view_character.body.outfit,
        ),
    )


def _presence_entries(raw: list[str]) -> list[ActorId | Literal["Player"]]:
    return ["Player" if item == "Player" else ActorId(item) for item in raw]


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


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Start-session step requires stage {stage}")

    async def resolve_request(
        self,
        *,
        store: FileStore,
        locks: LockRegistry,
        assets: FileStore,
        presets: PresetReader,
    ) -> Self:
        """Ref main.py start_session 507-603: fill request omissions from its scenario.

        A named scenario is a user scenario falling back to an immutable builtin; a
        request with neither characters nor scene uses the first builtin. No I/O
        beyond those reads and preset lookups; nothing is persisted here.
        """
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Start session requires input")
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
                characters[ActorId(raw_cid)] = _character_from_preset(preset.character)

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
                present_characters=_presence_entries(authored.present_characters),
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
                {
                    ActorId(cid): PresetName(name)
                    for cid, name in scenario.character_preset_ids.items()
                }
                if scenario is not None
                else {}
            )
        )
        manifest = deepcopy(initial.physical_entities)
        if manifest is None and scenario is not None:
            manifest = deepcopy(scenario.physical_entities)

        self.container.resolved = Setup(
            characters=characters or None,
            scene=scene,
            controlled_character_id=controlled_id,
            narrator_directives=directives,
            character_preset_ids=preset_ids,
            scenario_source_id=initial.scenario_name or "",
            physical_entities=manifest,
        )
        self.container.stage = "resolved"
        return self

    async def filter_start(self, *, on_start: SessionStartHook | None) -> Self:
        self._require("resolved")
        resolved = self.container.resolved
        if resolved is None:
            raise RuntimeError("Start session requires a resolved request")
        cfg = deepcopy(resolved)
        if on_start is not None:
            cfg = await on_start(cfg)
        self.container.config = cfg
        self.container.stage = "started"
        return self

    async def resolve_and_draft(
        self,
        *,
        assets: FileStore,
        presets: PresetReader,
        new_session_id: Callable[[], SessionId],
        now: Callable[[], str],
    ) -> Self:
        self._require("started")
        cfg = self.container.config
        if cfg is None:
            raise RuntimeError("Start session requires filtered configuration")
        wholly_default = cfg.characters is None and cfg.scene is None
        scenario: ScenarioDefinition | None = None
        if cfg.characters is None or cfg.scene is None:
            scenario = loading_default_scenario.run(
                DefaultScenarioInput(None), assets=assets
            ).definition

        if cfg.characters is not None:
            if not cfg.characters:
                raise ValueError("The session needs at least one character.")
            characters = deepcopy(cfg.characters)
        else:
            if scenario is None or not scenario.character_preset_ids:
                raise ValueError(
                    "The session needs at least one character, and the default "
                    "scenario is corrupted."
                )
            characters = {}
            for raw_cid, raw_preset in scenario.character_preset_ids.items():
                preset = await presets.read(PresetName(raw_preset))
                if preset is None:
                    raise ValueError("The default scenario links a missing character preset.")
                characters[ActorId(raw_cid)] = _character_from_preset(preset.character)

        if cfg.scene is not None:
            scene = deepcopy(cfg.scene)
        elif scenario is not None and scenario.scene is not None:
            borrowed_present = (
                _presence_entries(scenario.scene.present_characters)
                if cfg.characters is None
                else []
            )
            scene = Scene(
                location=scenario.scene.location,
                time_of_day=scenario.scene.time_of_day,
                present_characters=borrowed_present,
                physical_facts=dict(scenario.scene.physical_facts),
                zones={},
                positions={},
            )
        else:
            raise ValueError("No default scene available.")

        controlled_id = (
            cfg.controlled_character_id
            if cfg.controlled_character_id in characters
            else next(iter(characters))
        )
        if scene.present_characters:
            scene.present_characters = admitting_presence.run(
                PresenceInput(
                    [str(item) for item in scene.present_characters],
                    tuple(characters),
                    controlled_id,
                )
            )
        else:
            scene.present_characters = [*characters, "Player"]

        preset_links: dict[ActorId, PresetName] = (
            dict(cfg.character_preset_ids)
            if cfg.character_preset_ids
            else (
                {
                    ActorId(cid): PresetName(name)
                    for cid, name in scenario.character_preset_ids.items()
                }
                if cfg.characters is None and scenario is not None
                else {}
            )
        )
        if set(preset_links) - set(characters):
            raise ValueError("A preset can only be linked to a character in this session.")
        if len(set(preset_links.values())) != len(preset_links):
            raise ValueError("A character preset can only be linked once in a session.")
        for preset_name in preset_links.values():
            if await presets.read(preset_name) is None:
                raise ValueError("Referenced character preset was not found.")

        physical_manifest = (
            cfg.physical_entities
            if cfg.physical_entities is not None
            else (
                (scenario.physical_entities or [])
                if wholly_default and scenario is not None
                else []
            )
        )
        durable_state = bootstrapping_physical.run(
            BootstrapInput(physical_manifest, frozenset(characters))
        )

        session_id = new_session_id()
        self.container.session_id = session_id
        self.container.draft = SessionState(
            session_id=session_id,
            characters=characters,
            control=ControlOwnership(controlled_id),
            scene=scene,
            history=InputHistory(compacted_through=0, inputs=[]),
            created_at=now(),
            narrator_directives=cfg.narrator_directives,
            story_summary="",
            revision=0,
            plugin_state=PluginDocuments({}),
            compaction_stack=[],
            character_preset_ids=preset_links,
            scenario_source_id=cfg.scenario_source_id,
            presence_edit_stack=[],
            character_perspectives={},
            turns_since_injected_event=0,
            direction=None,
            narrative_tick=0,
            # Ref models.py:420: -999 means "never intervened", so the refractory
            # window (narrative_tick - last_intervention_tick) is open from tick 0.
            watcher=WatcherState(quiet_turns=0, last_intervention_tick=-999, silence_spent=False),
            dispositions=Dispositions(per_dyad={}),
            durable_state=durable_state,
            front_state=FrontState(
                revision=0, fronts=[], events=[], decisions=[], scheduler_cursor=None
            ),
            schema_version=SESSION_SCHEMA_VERSION,
        )
        self.container.stage = "drafted"
        return self

    async def filter_before_commit(self, *, on_before_commit: BeforeCommitHook | None) -> Self:
        self._require("drafted")
        draft = self.container.draft
        if draft is None:
            raise RuntimeError("Start session before_commit requires draft")
        candidate = deepcopy(draft)
        if on_before_commit is not None:
            candidate = await on_before_commit(candidate)
        self.container.draft = candidate
        self.container.stage = "before_committed"
        return self

    def admit_and_publish(self, *, store: FileStore) -> Self:
        self._require("before_committed")
        candidate = self.container.draft
        if candidate is None:
            raise RuntimeError("Start session publish requires admitted draft")
        admitting_physical.run(
            PhysicalAdmitInput(candidate.durable_state, frozenset(candidate.characters))
        )
        admitting_state.run(StateAdmitInput(candidate))
        publishing.run(PublishInput(candidate, checkpoint=None), store=store)
        self.container.committed = candidate
        self.container.stage = "published"
        return self

    async def warn_and_after_commit(
        self,
        *,
        warning_log: ContractWarningLog | None,
        on_after_commit: AfterCommitHook | None,
    ) -> Self:
        self._require("published")
        committed = self.container.committed
        if committed is None:
            raise RuntimeError("Start session after_commit requires committed state")
        hits = scanning_ontology.run(OntologyInput(committed.narrator_directives))
        if hits and warning_log is not None:
            warning_log.record(
                ContractWarningRecord(committed.session_id, tuple(sorted(set(hits))))
            )
        if on_after_commit is not None:
            await on_after_commit(deepcopy(committed))
        self.container.stage = "finished"
        return self

    def materialize(self) -> SessionId:
        self._require("finished")
        if self.container.session_id is None:
            raise RuntimeError("Start session has not assigned an identity")
        return self.container.session_id
