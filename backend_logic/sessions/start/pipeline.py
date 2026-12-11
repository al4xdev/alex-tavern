from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.catalog.scenarios.contracts import ScenarioDefinition
from backend_logic.catalog.scenarios.defaults import run as loading_default_scenario
from backend_logic.catalog.scenarios.defaults.contracts import Input as DefaultScenarioInput
from backend_logic.conversation.ontology import run as scanning_ontology
from backend_logic.conversation.ontology.contracts import Input as OntologyInput
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId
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
from ..state.history import InputHistory, WatcherState
from ..state.schema import SESSION_SCHEMA_VERSION
from .candidate import run as settling_candidate
from .cast import character_from_preset, presence_entries
from .committed import run as observing_commit
from .container import Container, Stage
from .contracts import ContractWarningLog, ContractWarningRecord, Input, PresetReader
from .request import run as resolving_request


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
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Start session requires input")
        self.container.config = await resolving_request.run(
            initial, store=store, locks=locks, assets=assets, presets=presets
        )
        self.container.stage = "resolved"
        return self

    async def resolve_and_draft(
        self,
        *,
        assets: FileStore,
        presets: PresetReader,
        new_session_id: Callable[[], SessionId],
        now: Callable[[], str],
    ) -> Self:
        self._require("resolved")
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
                characters[ActorId(raw_cid)] = character_from_preset(preset.character)

        if cfg.scene is not None:
            scene = deepcopy(cfg.scene)
        elif scenario is not None and scenario.scene is not None:
            borrowed_present = (
                presence_entries(scenario.scene.present_characters)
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

    async def settle_candidate(self) -> Self:
        """The pre-commit seam; everything it returns is admitted below."""
        self._require("drafted")
        draft = self.container.draft
        if draft is None:
            raise RuntimeError("Start session candidate requires the draft")
        self.container.draft = await settling_candidate.run(draft)
        self.container.stage = "settled"
        return self

    def admit_and_publish(self, *, store: FileStore) -> Self:
        self._require("settled")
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

    async def observe_commit(self) -> Self:
        self._require("published")
        committed = self.container.committed
        if committed is None:
            raise RuntimeError("Start session observation requires committed state")
        try:
            # A detached copy: the seam's changes are never saved or seen by later steps.
            await observing_commit.run(deepcopy(committed))
        except BaseException as error:
            error.add_note("Session already committed; do not start it again")
            raise
        self.container.stage = "observed"
        return self

    def warn(self, *, warning_log: ContractWarningLog | None) -> Self:
        self._require("observed")
        committed = self.container.committed
        if committed is None:
            raise RuntimeError("Start session warning requires committed state")
        hits = scanning_ontology.run(OntologyInput(committed.narrator_directives))
        if hits and warning_log is not None:
            warning_log.record(
                ContractWarningRecord(committed.session_id, tuple(sorted(set(hits))))
            )
        self.container.stage = "finished"
        return self

    def materialize(self) -> SessionId:
        self._require("finished")
        if self.container.session_id is None:
            raise RuntimeError("Start session has not assigned an identity")
        return self.container.session_id
