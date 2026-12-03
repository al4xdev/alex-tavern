import asyncio
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from time import perf_counter
from typing import Literal, Self
from uuid import uuid4

from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts
from backend_logic.roles.alignment.impulse import run as alignment_impulse
from backend_logic.roles.alignment.impulse.contracts import Input as AlignmentInput
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.roles.director.beat.contracts import DirectorBeatProposal
from backend_logic.roles.director.physical.capture import run as capturing_physical
from backend_logic.roles.director.physical.capture.contracts import Input as PhysicalCaptureInput
from backend_logic.roles.director.planning.decisions.capture import run as capturing_decisions
from backend_logic.roles.director.planning.decisions.capture.contracts import (
    Input as DecisionCaptureInput,
)
from backend_logic.roles.director.planning.roteiro.contracts import Input as RoteiroInput
from backend_logic.roles.director.planning.roteiro.run import run as roteiro_run
from backend_logic.roles.disposition.appraise import run as disposition_appraise
from backend_logic.roles.disposition.appraise.contracts import Input as DispositionAppraiseInput
from backend_logic.roles.drive import run as driving
from backend_logic.roles.drive.contracts import Input as DriveInput
from backend_logic.roles.perspective.ensure import run as ensuring_perspective
from backend_logic.roles.perspective.ensure.contracts import Input as PerspectiveEnsureInput
from backend_logic.roles.watcher.audit import run as watcher_audit
from backend_logic.roles.watcher.audit.contracts import Input as WatcherAuditInput
from backend_logic.roles.watcher.recover import run as watcher_recover
from backend_logic.roles.watcher.recover.contracts import Input as WatcherRecoverInput
from backend_logic.sessions.compaction.automatic.gate import run as gating
from backend_logic.sessions.compaction.automatic.gate.contracts import Input as GateInput
from backend_logic.sessions.compaction.automatic.gate.contracts import StatusLog, StatusRecord
from backend_logic.sessions.compaction.automatic.preparer.port import SessionPreparer
from backend_logic.sessions.compaction.automatic.probe.messages.port import DraftProbe
from backend_logic.sessions.compaction.complete import run as completing_compaction
from backend_logic.sessions.compaction.complete.contracts import CompactLog, CompactRecord
from backend_logic.sessions.compaction.complete.contracts import (
    Input as CompactionCompleteInput,
)
from backend_logic.sessions.compaction.contracts import Clock
from backend_logic.sessions.compaction.prepare.assemble.contracts import Draft as CompactionDraft
from backend_logic.sessions.compaction.prepare.contracts import Report
from backend_logic.sessions.compaction.prepare.preparation.contracts import (
    BeforeCommit as CompactionBeforeCommit,
)
from backend_logic.sessions.compaction.prepare.preparation.contracts import Prepared
from backend_logic.sessions.compaction.prepare.progress.emitter import Emitter
from backend_logic.sessions.compaction.prepare.request.contracts import (
    Settings as CompactionSettings,
)
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord, InputRecord
from backend_logic.sessions.state.history_encode.run import run as history_encode_run
from backend_logic.sessions.state.load import run as loading
from backend_logic.sessions.turn.beat import run as beating
from backend_logic.sessions.turn.beat.contracts import Input as BeatInput
from backend_logic.sessions.turn.canon import run as applying_canon
from backend_logic.sessions.turn.canon.contracts import ApplyCanon, ApplyTimeSkip
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.input.contracts import (
    EffectiveObservation,
    InputContext,
    InputFilter,
    InputObserver,
    InputTexts,
    SubmittedObservation,
)
from backend_logic.sessions.turn.narration import run as narrating
from backend_logic.sessions.turn.narration.contracts import Input as NarrationInput
from backend_logic.sessions.turn.physical_admit import run as admitting_physical
from backend_logic.sessions.turn.physical_admit.contracts import Input as PhysicalAdmitInput
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.sessions.turn.present import run as presenting
from backend_logic.sessions.turn.present.contracts import CanonicalBeat
from backend_logic.sessions.turn.present.contracts import Input as PresentInput
from backend_logic.sessions.turn.publish import run as publishing
from backend_logic.sessions.turn.publish.contracts import Input as PublishInput
from backend_logic.sessions.turn.speakers import run as speaking
from backend_logic.sessions.turn.speakers.contracts import Input as SpeakersInput
from backend_logic.sessions.turn.speakers.pipeline import Pipe as SpeakersPipe
from backend_logic.storage.files import FileStore
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.admit import run as admitting_fronts
from backend_logic.world.fronts.admit.contracts import Input as FrontAdmitInput
from backend_logic.world.fronts.contracts import FrontEvent, FrontState
from backend_logic.world.fronts.resolution import run as resolving_fronts
from backend_logic.world.fronts.resolution.contracts import (
    AcknowledgeDraft,
    AdmitFrontEvents,
    AttestDecisionResponses,
    FrontRequest,
    PhysicalAttainment,
    PrepareDecisionResponses,
    RoundCandidate,
    RoundSelection,
    SelectRound,
    StageDecisionRequests,
    StageFrontResolution,
    StopReason,
)

from .container import Container, Stage
from .contracts import (
    AutonomousBurstRecord,
    DirectorStageName,
    DirectorStageRecord,
    DirectorStageStatus,
    DriveSchedulerRecord,
    EffectiveInputView,
    Input,
    TurnHooks,
    TurnResult,
    TurnSinks,
    UnansweredPlayerRecord,
    WitnessClampRecord,
)


class _PassThroughInputFilter:
    async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
        return initial


class _PassThroughCompactionBeforeCommit:
    async def __call__(self, draft: CompactionDraft) -> CompactionDraft:
        return draft


class _PassThroughOutputFilter:
    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        return initial


class _NoopInputObserver:
    """Explicit null port: the caller bound no turn-input evidence sink."""

    def submitted(self, initial: SubmittedObservation) -> None:
        pass

    def effective(self, initial: EffectiveObservation) -> None:
        pass


class _NoopStatusLog:
    def record(self, status: StatusRecord) -> None:
        pass


class _NoopCompactLog:
    def record(self, entry: CompactRecord) -> None:
        pass


@dataclass(frozen=True)
class _Hint:
    """This beat's UPCOMING EVENT line and its provenance (ref `_resolve_beat_hint`).

    injected: produced by the world (counts for turns_since_injected_event);
    control: a Director control signal, not a perceivable event;
    deadline: the act deadline's staged event (its manifestation advances the act).
    """

    text: str
    injected: bool
    control: bool
    deadline: bool


def _require_front(front_state: FrontState | None) -> FrontState:
    if front_state is None:
        raise RuntimeError("Front resolution produced no front state")
    return front_state


def _repeats_event_text(content: str, previous: list[str]) -> bool:
    """Ref perception.repeats_event_text (threshold 0.8): fuzzy per text."""
    normalized = " ".join(content.lower().split())
    return any(
        SequenceMatcher(None, normalized, " ".join(prior.lower().split())).ratio() > 0.8
        for prior in previous
    )


def _bound_event_indices(proposal: DirectorBeatProposal) -> set[int]:
    """Ref director_events.bound_perception_event_indices: structural links only."""
    physical = proposal.physical_proposal
    bound: set[int] = set()
    for request in proposal.decision_requests:
        bound.update(request.depends_on_event_indices)
    bound.update(response.resolution_event_index for response in proposal.decision_responses)
    bound.update(link.perception_event_index for link in physical.registrations)
    bound.update(link.perception_event_index for link in physical.transitions)
    bound.update(link.perception_event_index for link in physical.body_updates)
    if proposal.manifested_event_index is not None:
        bound.add(proposal.manifested_event_index)
    return bound


def _select_events(proposal: DirectorBeatProposal, keep: list[int]) -> DirectorBeatProposal:
    """Ref director_events.select_perception_events: keep accepted occurrences and
    atomically rebase every positional link. A decision or physical consequence cannot
    outlive its declared occurrence; a dropped manifestation becomes None."""
    events = proposal.perception_events
    physical = proposal.physical_proposal
    moved = {source: target for target, source in enumerate(keep)}
    linked = _bound_event_indices(proposal) - (
        {proposal.manifested_event_index} if proposal.manifested_event_index is not None else set()
    )
    if not linked <= moved.keys():
        raise ValueError("Decision or physical consequence lost its linked perception event")
    return replace(
        proposal,
        perception_events=[events[index] for index in keep],
        decision_requests=[
            replace(
                item, depends_on_event_indices=[moved[i] for i in item.depends_on_event_indices]
            )
            for item in proposal.decision_requests
        ],
        decision_responses=[
            replace(item, resolution_event_index=moved[item.resolution_event_index])
            for item in proposal.decision_responses
        ],
        physical_proposal=replace(
            physical,
            registrations=[
                replace(item, perception_event_index=moved[item.perception_event_index])
                for item in physical.registrations
            ],
            transitions=[
                replace(item, perception_event_index=moved[item.perception_event_index])
                for item in physical.transitions
            ],
            body_updates=[
                replace(item, perception_event_index=moved[item.perception_event_index])
                for item in physical.body_updates
            ],
        ),
        manifested_event_index=(
            None
            if proposal.manifested_event_index is None
            else moved.get(proposal.manifested_event_index)
        ),
    )


def _filter_burst_events(proposal: DirectorBeatProposal, told: list[str]) -> DirectorBeatProposal:
    """Ref `_filter_burst_events`: a stimulus already told this burst is resolved once.

    Near-repeated events are dropped in stable admission order, except events bound by
    a decision, a physical consequence or the manifestation.
    """
    bound = _bound_event_indices(proposal)
    keep = [
        index
        for index, event in enumerate(proposal.perception_events)
        if index in bound or not _repeats_event_text(event.content, told)
    ]
    filtered = _select_events(proposal, keep)
    told.extend(event.content for event in filtered.perception_events)
    return filtered


def _new_id() -> str:
    return uuid4().hex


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
            raise RuntimeError(f"Turn execution step requires stage {stage}")

    def check_submission(self) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Turn execution requires input")
        self.container.checked = checking.run(initial.submission)
        self.container.stage = "checked"
        return self

    async def load_and_prepare(
        self,
        *,
        store: FileStore,
        input_filter: InputFilter | None,
        observer: InputObserver | None,
        new_operation_id: Callable[[], str],
    ) -> Self:
        self._require("checked")
        initial, checked = self.container.input, self.container.checked
        if initial is None or checked is None:
            raise RuntimeError("Turn preparation requires checked submission")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        active_filter: InputFilter = (
            input_filter if input_filter is not None else _PassThroughInputFilter()
        )
        prepared = await preparing.run(
            PrepareInput(state, checked),
            input_filter=active_filter,
            observer=observer if observer is not None else _NoopInputObserver(),
            new_operation_id=new_operation_id,
        )
        self.container.prepared = prepared
        self.container.uncompacted = state
        self.container.candidate = deepcopy(state)
        self.container.before_input_fronts = deepcopy(state.front_state)
        self.container.stage = "prepared"
        return self

    async def maybe_auto_compact(
        self,
        *,
        store: FileStore,
        call: ModelCall,
        clock: Clock,
        before_commit: CompactionBeforeCommit | None,
        status_log: StatusLog | None,
    ) -> Self:
        self._require("prepared")
        initial, prepared, candidate = (
            self.container.input,
            self.container.prepared,
            self.container.candidate,
        )
        if initial is None or prepared is None or candidate is None:
            raise RuntimeError("Automatic compaction requires prepared turn")
        settings = initial.settings
        if not settings.automatic_compaction_enabled:
            self.container.stage = "compacted"
            return self
        draft = drafting.run(DraftInput(prepared, None))
        probe = DraftProbe(draft)
        comp_settings = CompactionSettings(
            settings.compaction_keep_recent_turns,
            settings.context_max,
            settings.summarizer_max_tokens,
        )
        before_commit_fn: CompactionBeforeCommit = (
            before_commit if before_commit is not None else _PassThroughCompactionBeforeCommit()
        )
        status_log_fn: StatusLog = status_log if status_log is not None else _NoopStatusLog()
        preparer = SessionPreparer(
            prepared.before,
            comp_settings,
            store=store,
            call=call,
            before_commit=before_commit_fn,
            encode=history_encode_run,
            clock=clock,
        )
        out = await gating.run(
            GateInput(
                initial.session_id,
                prepared.turn_number,
                settings.automatic_compaction_enabled,
                settings.context_max,
                settings.narrator_max_tokens,
                settings.automatic_compaction_threshold_percent,
                len(prepared.before.history.inputs),
            ),
            probe=probe,
            preparer=preparer,
            status_log=status_log_fn,
        )
        if isinstance(out, Prepared):
            compacted_state = deepcopy(out.assembled.state)
            self.container.compaction_prepared = out
            self.container.compaction_summary = out.assembled.result
            candidate.history = compacted_state.history
            candidate.story_summary = compacted_state.story_summary
            candidate.plugin_state = compacted_state.plugin_state
            candidate.compaction_stack = [*candidate.compaction_stack, compacted_state.entry]
        elif isinstance(out, Report):
            self.container.compaction_report = out
            self.container.compaction_summary = out
        self.container.stage = "compacted"
        return self

    def persist_input(self) -> Self:
        self._require("compacted")
        prepared, candidate = self.container.prepared, self.container.candidate
        if prepared is None or candidate is None:
            raise RuntimeError("Input persistence requires prepared turn")
        checkpoint_id = (
            self.container.compaction_prepared.assembled.state.checkpoint.checkpoint_id
            if self.container.compaction_prepared is not None
            else None
        )
        candidate.history.inputs.append(
            InputRecord(
                prepared.turn_number,
                deepcopy(prepared.anchor),
                checkpoint_id,
                list(prepared.records),
            )
        )
        self.container.stage = "input_persisted"
        return self

    def _stage(
        self,
        sinks: TurnSinks,
        stage: DirectorStageName,
        started: float,
        *,
        front_id: str | None = None,
        attempt: int = 0,
        status: DirectorStageStatus = "ok",
        proposals: int = 1,
    ) -> None:
        initial, prepared = self.container.input, self.container.prepared
        if sinks.director_stage is None or initial is None or prepared is None:
            return
        sinks.director_stage.record(
            DirectorStageRecord(
                initial.session_id,
                prepared.turn_number,
                stage,
                (perf_counter() - started) * 1000,
                front_id,
                attempt,
                status,
                proposals,
            )
        )

    async def _resolve_hint(
        self,
        state: SessionState,
        beat_index: int,
        pending: str,
        *,
        call: ModelCall,
        sinks: TurnSinks,
    ) -> _Hint:
        """Ref `_resolve_beat_hint` (runner.py 1741-1829): this beat's UPCOMING EVENT.

        A manual event rewrites the unplayed future (roteiro event mode) and is never
        shown to the Director. Otherwise, in precedence: the drive scheduler's seed and
        the clock-skip invite (first beat of a skip), the act deadline's staged event
        (any beat), then the watcher's causal disruption.
        """
        initial, prepared = self.container.input, self.container.prepared
        if initial is None or prepared is None:
            raise RuntimeError("Hint resolution requires prepared input")
        settings, step = initial.settings, prepared.turn_number
        if beat_index == 0 and pending.strip():
            await roteiro_run(
                RoteiroInput(state, step, "event", event=pending),
                call=call,
                on_decision=sinks.on_roteiro_decision,
            )
            return _Hint("", injected=False, control=False, deadline=False)

        hint, injected, control = pending, False, False
        opening_skip = beat_index == 0 and prepared.move.routing.skip
        if opening_skip and not hint.strip():
            # CODE decides whether the world receives an autonomous event; a small call
            # writes only WHAT it is, always an external event, never a move for anyone.
            drive = await driving.run(DriveInput(state, step, settings.auto_events), call=call)
            if drive.event_seed:
                hint, injected = drive.event_seed, True
            if sinks.drive_scheduler is not None:
                sinks.drive_scheduler.record(
                    DriveSchedulerRecord(
                        initial.session_id,
                        step,
                        drive.decision,
                        drive.event_seed,
                    )
                )
        if opening_skip and not hint.strip():
            # Task 40 v2: exact invite text validated by replay (ref runner.py:197).
            # A control signal for the Director, never a perceivable event.
            hint = (
                "CLOCK SIGNAL: the scene has produced no material change for 2 turns; "
                "only waiting remains. Compress time now (time_skip_ticks) unless "
                "someone is visibly mid-action."
            )
            control = True
        # Roteiro maintenance runs per beat; its budget advances on the first beat only.
        maintained = await roteiro_run(
            RoteiroInput(
                state,
                step,
                "maintain",
                roteiro_enabled=settings.roteiro_enabled,
                first_beat=beat_index == 0,
            ),
            call=call,
            on_decision=sinks.on_roteiro_decision,
        )
        deadline = False
        if maintained.due_event and not hint.strip():
            hint, injected, deadline = maintained.due_event, True, True
        if not hint.strip():
            recovered = await watcher_recover.run(
                WatcherRecoverInput(state, step, enabled=settings.watcher_enabled), call=call
            )
            if recovered.event_now:
                hint, injected = recovered.event_now, True
        return _Hint(hint, injected=injected, control=control, deadline=deadline)

    async def resolve_burst(
        self,
        *,
        call: ModelCall,
        hooks: TurnHooks,
        sinks: TurnSinks,
    ) -> Self:
        """Ref `player_turn` bounded autonomous burst (runner.py 991-1449).

        Every round is captured once by the front scheduler; each candidate is one
        Director resolution on an isolated draft. An empty attempt spends no budget
        and is rolled back. Control returns as soon as the controlled actor is
        requested, without generating their speech. A forced speaker is one beat.
        """
        self._require("input_persisted")
        initial, prepared, candidate = (
            self.container.input,
            self.container.prepared,
            self.container.candidate,
        )
        if initial is None or prepared is None or candidate is None:
            raise RuntimeError("Beat resolution requires persisted input")
        settings, step, move = initial.settings, prepared.turn_number, prepared.move
        game = candidate
        forced = move.effective_force_speaker
        controlled = game.control.controlled_character_id
        responding_to = move.responding_to
        max_beats = 1 if forced is not None else max(1, settings.autonomous_burst_max_beats)
        multi_beat = max_beats > 1

        async def alignment_lookup(state: SessionState, cid: ActorId, step_arg: int, /) -> str:
            out = await alignment_impulse.run(
                AlignmentInput(
                    state,
                    cid,
                    step_arg,
                    roteiro_enabled=settings.roteiro_enabled,
                    alignment_enabled=settings.character_roteiro_alignment_enabled,
                ),
                call=call,
            )
            return out.rendered

        beats: list[CanonicalBeat] = []
        told_events: list[str] = []
        stop_reason = StopReason.BUDGET_REACHED
        pending_hint = move.texts.event
        any_injected = False
        selection: RoundSelection | None = None
        round_candidates: list[RoundCandidate] = []
        resolution_started = perf_counter()
        accepted_input_events: list[FrontEvent] = []
        resolved_front_ids: list[str] = []
        accepted_deadline_ref: str | None = None
        control_requested = False
        clock_advanced = False
        beat_index = 0
        round_accepted_start = 0
        empty_work: set[tuple[str | None, tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = (
            set()
        )

        def fact_references(state: SessionState) -> frozenset[str]:
            return frozenset(
                f"{entity.entity_id}.{dimension}"
                for entity in state.durable_state.physical_entities.values()
                for dimension in entity.dimensions
            )

        def select(state: SessionState, requests: tuple[FrontRequest, ...]) -> RoundSelection:
            external = requests if not move.routing.skip or forced is not None else ()
            scheduled = requests if move.routing.skip and forced is None else ()
            selected = resolving_fronts.run(
                SelectRound(
                    state.front_state,
                    frozenset(state.characters),
                    fact_references(state),
                    external_requests=external,
                    scheduled_requests=scheduled,
                    controlled_actor_ids=frozenset({controlled}),
                    responding_to=responding_to if requests else None,
                    accepted_resolutions=len(beats),
                    operational_budget=max_beats,
                ),
                new_id=_new_id,
            ).selection
            if selected is None:
                raise RuntimeError("Front scheduler produced no selection")
            return selected

        while len(beats) < max_beats:
            resolution_start = 0 if beat_index == 0 else len(game.history.inputs[-1].records)
            if selection is None:
                hint = await self._resolve_hint(
                    game, beat_index, pending_hint, call=call, sinks=sinks
                )
                forced_actor = forced if forced is not None and forced != "Narrator" else None
                focus_actor = forced_actor if forced_actor in game.characters else controlled
                response_decision = next(
                    (d for d in game.front_state.decisions if d.decision_id == responding_to),
                    None,
                )
                active = [
                    front.front_id
                    for front in game.front_state.fronts
                    if front.status == "active" and focus_actor in front.participants
                ]
                if len(active) > 1:
                    raise ValueError("Actor has multiple active front assignments")
                focus_front = (
                    response_decision.front_id
                    if response_decision is not None
                    else (active[0] if active else None)
                )
                request = FrontRequest(
                    focus_front,
                    forced_actor if forced_actor in game.characters else None,
                )
                selection = select(game, (request,))
                round_candidates = list(selection.candidates)
                round_accepted_start = len(beats)
            else:
                hint = _Hint("", injected=False, control=False, deadline=False)
                if not round_candidates:
                    if control_requested or selection.stop_reason == StopReason.CONTROLLED_ACTOR:
                        stop_reason = StopReason.CONTROLLED_ACTOR
                        break
                    selection = select(game, ())
                    round_candidates = [
                        item
                        for item in selection.candidates
                        if (item.front_id, item.actor_ids, item.decision_ids, item.event_ids)
                        not in empty_work
                    ]
                    round_accepted_start = len(beats)
            if not round_candidates:
                stop_reason = selection.stop_reason or StopReason.NOTHING_ELIGIBLE
                break

            work = round_candidates.pop(0)
            work_identity = (work.front_id, work.actor_ids, work.decision_ids, work.event_ids)
            front_id = work.front_id

            preparation_started = perf_counter()
            physical_context = capturing_physical.run(
                PhysicalCaptureInput(
                    game.revision,
                    game.characters,
                    game.scene,
                    game.front_state,
                    game.durable_state,
                    front_id,
                )
            )
            decision_context = capturing_decisions.run(
                DecisionCaptureInput(
                    game.revision,
                    game.characters,
                    game.scene,
                    game.front_state,
                    game.durable_state,
                    front_id,
                )
            )
            self._stage(sinks, "preparation", preparation_started, front_id=front_id, attempt=1)
            generation_started = perf_counter()
            generation_status: DirectorStageStatus = "failed"
            try:
                proposal = await beating.run(
                    BeatInput(
                        state=game,
                        step=step,
                        forced_speaker=forced,
                        hint=hint.text,
                        hint_is_control=hint.control,
                        front_id=front_id,
                        selected_event_ids=work.event_ids,
                        physical_context=physical_context,
                        decision_context=decision_context,
                        output_tokens=settings.narrator_max_tokens,
                    ),
                    call=call,
                    on_context=hooks.narrator_context,
                    on_schema=hooks.narrator_schema,
                    on_call=hooks.narrator_call,
                    on_output=hooks.narrator_output,
                )
                generation_status = "ok"
            except asyncio.CancelledError:
                generation_status = "cancelled"
                raise
            finally:
                self._stage(
                    sinks,
                    "generation",
                    generation_started,
                    front_id=front_id,
                    attempt=1,
                    status=generation_status,
                )
            admission_started = perf_counter()
            self._report_witness_clamps(proposal, sinks)
            if multi_beat:
                proposal = _filter_burst_events(proposal, told_events)

            # A manual force wins over whatever the Director returned.
            queue: tuple[ActorId | Literal["Narrator"], ...] = (
                (forced,) if forced is not None else ()
            )
            if forced is None:
                for speaker in (*work.actor_ids, *proposal.next_speakers):
                    if speaker not in queue:
                        queue = (*queue, speaker)
            for answer in proposal.decision_responses:
                if answer.actor_ref == controlled and not any(
                    pending.decision_id == responding_to
                    and pending.actor_id == controlled
                    and pending.question == answer.question
                    for pending in decision_context.pending
                ):
                    raise ValueError("Controlled actor answer requires its explicit response link")
            if clock_advanced and proposal.time_skip_ticks:
                raise ValueError("World time has already advanced for this input")
            # The only place "the world ignored my message" is still distinguishable.
            if (
                beat_index == 0
                and not move.routing.skip
                and (move.texts.speech or move.texts.action)
                and queue == ("Narrator",)
                and sinks.unanswered_player is not None
            ):
                sinks.unanswered_player.record(
                    UnansweredPlayerRecord(
                        initial.session_id,
                        step,
                        len([c for c in game.scene.present_characters if c != "Player"]),
                    )
                )

            before_resolution = deepcopy(game)
            work_state = deepcopy(game)
            canon_out = applying_canon.run(
                ApplyCanon(
                    work_state,
                    proposal.scene_update,
                    proposal.zone_moves,
                    proposal.zone_link_updates,
                    step,
                ),
                log=sinks.canon_log,
            )
            work_state = canon_out.state
            scene_changed = bool(canon_out.scene_update)
            # Ref `_admissible_speech_intents` (runner.py 2518-2592): refused audible
            # speech must not reappear in memory, rendering or completion evidence, so
            # the refusal selects the proposal's events before any admission. The
            # speaker queue re-admits the surviving list, which refuses nothing new.
            admitted_speech = (
                SpeakersPipe.get(
                    SpeakersInput(
                        state=work_state,
                        queue=(),
                        events=tuple(proposal.perception_events),
                        step=step,
                        turn_audience=move.routing.audience,
                        output_tokens=settings.character_max_tokens,
                        language=settings.language,
                    )
                )
                .admit_intents(on_speech_drop=sinks.on_speech_drop)
                .container.pruned_events
            )
            proposal = _select_events(
                proposal,
                [
                    index
                    for index, event in enumerate(proposal.perception_events)
                    if any(event is kept for kept in admitted_speech)
                ],
            )
            try:
                physical_out = admitting_physical.run(
                    PhysicalAdmitInput(work_state, proposal, physical_context, step),
                    new_id=_new_id,
                )
            except Exception:
                self._stage(
                    sinks,
                    "admission",
                    admission_started,
                    front_id=front_id,
                    attempt=1,
                    status="failed",
                )
                raise
            work_state.durable_state = physical_out.durable_state
            for cid, body in physical_out.bodies.items():
                work_state.characters[cid].body = body
            injected_event = hint.injected and proposal.manifested_event_index is not None
            if proposal.time_skip_ticks > 0:
                time_skip_out = applying_canon.run(
                    ApplyTimeSkip(
                        work_state,
                        proposal.time_skip_ticks,
                        proposal.time_skip_summary,
                        step,
                        len(proposal.perception_events),
                    ),
                    log=sinks.canon_log,
                )
                work_state = time_skip_out.state
                if time_skip_out.appended_event is not None:
                    proposal.perception_events.append(time_skip_out.appended_event)

            admitted_events = resolving_fronts.run(
                AdmitFrontEvents(
                    work_state.front_state,
                    proposal,
                    front_id,
                    step,
                    physical_out.receipts_by_event,
                ),
                new_id=_new_id,
            ).events
            accepted_events = admitted_events if admitted_events is not None else []
            selected_front = next(
                (f for f in work_state.front_state.fronts if f.front_id == front_id), None
            )
            selected_beat = (
                next((b for b in selected_front.beats if b.status == "active"), None)
                if selected_front is not None
                else None
            )
            attainments = tuple(
                PhysicalAttainment(goal, event.event_id)
                for goal in (selected_beat.physical_conditions if selected_beat else [])
                if goal.mode == "attained"
                for event in accepted_events
                if any(
                    receipt.change_kind == "transition"
                    and (receipt.key, receipt.dimension, receipt.to_state)
                    == (goal.entity_key, goal.dimension, goal.state)
                    for receipt in event.physical_changes
                )
            )
            work_state.front_state = _require_front(
                resolving_fronts.run(
                    StageFrontResolution(
                        work_state.front_state,
                        work_state.durable_state,
                        frozenset(work_state.characters),
                        front_id,
                        accepted_events,
                        step,
                        attainments,
                    ),
                    new_id=_new_id,
                ).front_state
            )
            work_state.front_state = _require_front(
                resolving_fronts.run(
                    StageDecisionRequests(
                        work_state.revision,
                        work_state.front_state,
                        work_state.durable_state,
                        frozenset(
                            cid for cid in work_state.scene.present_characters if cid != "Player"
                        ),
                        frozenset(work_state.characters),
                        proposal,
                        decision_context,
                        accepted_events,
                        step,
                    ),
                    new_id=_new_id,
                ).front_state
            )
            work_state.front_state = _require_front(
                resolving_fronts.run(
                    AcknowledgeDraft(
                        work_state.front_state,
                        selection,
                        frozenset({front_id}),
                        frozenset(work_state.characters),
                        fact_references(work_state),
                    ),
                    new_id=_new_id,
                ).front_state
            )
            response_link = (
                responding_to
                if any(p.decision_id == responding_to for p in decision_context.pending)
                else None
            )
            prepared_responses = resolving_fronts.run(
                PrepareDecisionResponses(
                    work_state.revision,
                    work_state.front_state,
                    work_state.durable_state,
                    frozenset(work_state.characters),
                    proposal,
                    decision_context,
                    accepted_events,
                    step,
                    responding_to=response_link,
                    responding_actor_id=controlled if response_link is not None else None,
                ),
                new_id=_new_id,
            ).prepared
            if prepared_responses is None:
                raise RuntimeError("Decision responses were not prepared")
            game = work_state
            self._stage(sinks, "admission", admission_started, front_id=front_id, attempt=1)

            presentation_started = perf_counter()
            protected_physical = deepcopy(game.durable_state)
            protected_fronts = deepcopy(game.front_state)
            derivation_state = game

            async def prepare_perspective(
                viewer_id: ActorId, step_arg: int, /, source: SessionState = derivation_state
            ) -> None:
                await ensuring_perspective.run(
                    PerspectiveEnsureInput(
                        source,
                        viewer_id,
                        step_arg,
                        character_max_tokens=settings.character_max_tokens,
                        summarizer_max_tokens=settings.summarizer_max_tokens,
                    ),
                    call=call,
                )

            narration_out = await narrating.run(
                NarrationInput(
                    state=game,
                    events=tuple(proposal.perception_events),
                    queue=queue,
                    step=step,
                    multi_beat=multi_beat,
                    # Ref prose.py:528: blind prose shares the narrator's output budget.
                    output_tokens=settings.narrator_max_tokens,
                    context_max=settings.context_max,
                    min_words=settings.narrator_min_words,
                    blocking=proposal.blocking,
                ),
                call=call,
                prepare_perspective=prepare_perspective,
            )
            game.history.inputs[-1].records.extend(narration_out.records)
            speakers_out = await speaking.run(
                SpeakersInput(
                    state=game,
                    queue=queue,
                    events=tuple(proposal.perception_events),
                    step=step,
                    turn_audience=move.routing.audience,
                    output_tokens=settings.character_max_tokens,
                    context_max=settings.context_max,
                    max_sentences=settings.character_max_sentences,
                    language=settings.language,
                ),
                call=call,
                prepare_perspective=prepare_perspective,
                alignment_impulse=alignment_lookup,
                character_call_hook=hooks.character_call,
                character_output_hook=hooks.character_output,
                on_whisper_guard=sinks.on_whisper_guard,
                on_speech_drop=sinks.on_speech_drop,
            )
            if game.front_state != protected_fronts or game.durable_state != protected_physical:
                raise ValueError("Derived operation mutated admitted physical/front state")
            game.front_state = _require_front(
                resolving_fronts.run(
                    AttestDecisionResponses(
                        game.revision,
                        game.front_state,
                        prepared_responses,
                        frozenset(r.character_id for r in speakers_out.responses),
                    ),
                    new_id=_new_id,
                ).front_state
            )
            self._stage(sinks, "presentation", presentation_started, front_id=front_id, attempt=1)
            protected_fronts = deepcopy(game.front_state)
            records = game.history.inputs[-1].records
            if (
                accepted_events
                or game.front_state.decisions != before_resolution.front_state.decisions
            ) and len(records) == resolution_start:
                # An accepted physical occurrence survives an empty renderer: keep a
                # snapshot anchor without inventing reader prose.
                records.append(HistoryRecord("Narrator", "", "narration", False, None, "zone"))

            # An empty attempt spends no accepted-resolution budget and cannot erase
            # independent candidates already frozen this round; it is not retried.
            if (
                len(records) == resolution_start
                and not scene_changed
                and not proposal.time_skip_ticks
            ):
                control_requested = control_requested or controlled in queue
                stop_reason = (
                    StopReason.CONTROLLED_ACTOR
                    if control_requested
                    else StopReason.NOTHING_ELIGIBLE
                )
                game = before_resolution
                empty_work.add(work_identity)
                beat_index += 1
                if round_candidates or len(beats) > round_accepted_start:
                    continue
                break

            # Ref _stage_resolution: moods, then the late narrator.result hook.
            for cid, mood in (proposal.mood_updates or {}).items():
                if cid in game.characters:
                    game.characters[cid].mind.current_mood = mood
            if hooks.narrator_result is not None:
                game = await hooks.narrator_result(game, proposal, step)
            if game.durable_state != protected_physical or game.front_state != protected_fronts:
                raise ValueError("Late hook mutated admitted physical/front state")

            any_injected = any_injected or injected_event
            clock_advanced = clock_advanced or bool(proposal.time_skip_ticks)
            accepted_input_events.extend(accepted_events)
            if front_id is not None and front_id not in resolved_front_ids:
                resolved_front_ids.append(front_id)
            manifested = proposal.manifested_event_index
            if hint.deadline and manifested is not None:
                accepted_deadline_ref = accepted_events[manifested].public_reference
            control_requested = (
                control_requested
                or controlled in queue
                or any(
                    d.status == "pending" and d.actor_id == controlled
                    for d in game.front_state.decisions
                )
            )
            beats.append(
                CanonicalBeat(
                    narration_out.player_narration,
                    tuple(speakers_out.responses),
                    queue,
                    step,
                )
            )
            pending_hint = ""
            beat_index += 1
            if control_requested and not round_candidates:
                stop_reason = StopReason.CONTROLLED_ACTOR
                break
        else:
            stop_reason = (
                StopReason.CONTROLLED_ACTOR if control_requested else StopReason.BUDGET_REACHED
            )

        self._stage(sinks, "resolution_total", resolution_started, proposals=len(beats))
        accepted = bool(beats) or bool(game.history.inputs[-1].records)
        if beats:
            await roteiro_run(
                RoteiroInput(
                    game,
                    step,
                    "finalize",
                    roteiro_enabled=settings.roteiro_enabled,
                    accepted_events=tuple(accepted_input_events),
                    deadline_ref=accepted_deadline_ref,
                    resolved_front_ids=tuple(resolved_front_ids),
                ),
                call=call,
                on_decision=sinks.on_roteiro_decision,
            )
        if multi_beat and beats and sinks.autonomous_burst is not None:
            sinks.autonomous_burst.record(
                AutonomousBurstRecord(
                    initial.session_id,
                    beats[-1].turn_number,
                    len(beats),
                    stop_reason,
                    beats[0].turn_number,
                )
            )

        self.container.candidate = game
        self.container.beats = beats
        self.container.stop_reason = stop_reason
        self.container.injected_event = any_injected
        self.container.accepted = accepted
        self.container.stage = "resolved"
        return self

    def _report_witness_clamps(self, proposal: DirectorBeatProposal, sinks: TurnSinks) -> None:
        """Ref narrator._log_witness_clamps: an audible event that lost at least half of
        its proposed witnesses (subject excluded) to the zone clamp is reported."""
        initial, prepared = self.container.input, self.container.prepared
        if sinks.witness_clamp is None or initial is None or prepared is None:
            return
        kept: dict[ActorId, int] = {}
        for event in proposal.perception_events:
            if event.kind == "audible_speech" and event.subject != "Narrator":
                kept[event.subject] = max(kept.get(event.subject, 0), len(event.witnesses))
        for event in proposal.perception_events:
            if event.kind != "audible_speech" or event.subject == "Narrator":
                continue
            proposed = event.proposed_witness_count
            survived = kept.get(event.subject, 0)
            if proposed > 0 and survived <= proposed * 0.5:
                sinks.witness_clamp.record(
                    WitnessClampRecord(
                        initial.session_id, prepared.turn_number, event.subject, proposed, survived
                    )
                )

    async def publish(
        self,
        *,
        store: FileStore,
        call: ModelCall,
        hooks: TurnHooks,
        compact_log: CompactLog | None,
    ) -> Self:
        """Ref `_publish_turn`: publish once, only when the input was accepted.

        A burst whose every attempt was empty with no recorded input leaves storage
        untouched; a prepared automatic compaction is then discarded with it.
        """
        self._require("resolved")
        initial, prepared, candidate = (
            self.container.input,
            self.container.prepared,
            self.container.candidate,
        )
        if initial is None or prepared is None or candidate is None:
            raise RuntimeError("Publication requires resolved beat")
        settings = initial.settings
        step = prepared.turn_number
        uncompacted = self.container.uncompacted
        if uncompacted is None:
            raise RuntimeError("Publication requires the loaded session")

        if not self.container.accepted:
            comp_prep = self.container.compaction_prepared
            if comp_prep is not None:
                # Ref runner.py 1475-1486: preparation is not a transaction of its own;
                # an empty input discards even the compacted presentation.
                measured = comp_prep.assembled.result
                self.container.compaction_prepared = None
                self.container.compaction_summary = Report(
                    "not_needed",
                    "automatic",
                    "No input was accepted.",
                    measured.estimated_context,
                    measured.threshold,
                    measured.context_max,
                    len(uncompacted.compaction_stack),
                )
            self.container.candidate = uncompacted
            self.container.stage = "published"
            return self

        protected_physical = deepcopy(candidate.durable_state)
        protected_fronts = deepcopy(candidate.front_state)
        protected_compactions = deepcopy(candidate.compaction_stack)

        if hooks.turn_before_commit is not None:
            candidate = await hooks.turn_before_commit(candidate)
        if (
            candidate.durable_state != protected_physical
            or candidate.front_state != protected_fronts
        ):
            raise ValueError("Late hook mutated admitted physical/front state")

        candidate.turns_since_injected_event = (
            0 if self.container.injected_event else candidate.turns_since_injected_event + 1
        )

        await watcher_audit.run(
            WatcherAuditInput(candidate, step, enabled=settings.watcher_enabled),
            call=call,
        )
        await disposition_appraise.run(
            DispositionAppraiseInput(
                candidate, step, enabled=settings.disposition_feedback_enabled
            ),
            call=call,
        )

        if (
            candidate.durable_state != protected_physical
            or candidate.front_state != protected_fronts
            or candidate.compaction_stack != protected_compactions
        ):
            raise ValueError("Late hook or observer mutated admitted protected state")

        before_input_fronts = self.container.before_input_fronts
        if before_input_fronts is None:
            raise RuntimeError("Publication requires the pre-input front anchor")
        # Ref runner._publish_turn:2828: the whole input publishes its staged front
        # work once, advancing front_state.revision exactly once per committed input.
        candidate.front_state = admitting_fronts.run(
            FrontAdmitInput(
                current=before_input_fronts,
                draft=candidate.front_state,
                expected_revision=before_input_fronts.revision,
                expected_draft_revision=protected_fronts.revision,
                character_ids=frozenset(candidate.characters),
                fact_references=frozenset(
                    f"{entity.entity_id}.{dimension}"
                    for entity in candidate.durable_state.physical_entities.values()
                    for dimension in entity.dimensions
                ),
            )
        )
        candidate.revision = prepared.base_revision + 1
        comp_prep = self.container.compaction_prepared
        checkpoint = comp_prep.assembled.state.checkpoint if comp_prep is not None else None
        publish_out = publishing.run(
            PublishInput(candidate, prepared.base_revision, step, prepared.anchor, checkpoint),
            store=store,
        )
        candidate = publish_out.state

        if comp_prep is not None and hooks.compaction_after_commit is not None:
            await completing_compaction.run(
                CompactionCompleteInput(
                    candidate,
                    comp_prep.assembled.result,
                    step - 1,
                    comp_prep.completed_units,
                    comp_prep.total_units,
                ),
                log=compact_log if compact_log is not None else _NoopCompactLog(),
                after_commit=hooks.compaction_after_commit,
                emitter=Emitter(comp_prep.assembled.state.checkpoint.checkpoint_id, None),
            )

        if hooks.turn_after_commit is not None:
            await hooks.turn_after_commit(candidate)

        self.container.candidate = candidate
        self.container.stage = "published"
        return self

    async def present(
        self,
        *,
        output_filter: OutputFilter | None,
        new_operation_id: Callable[[], str],
    ) -> Self:
        """Ref `_present_output(game, "turn", result)` under the turn lock: the reader
        projection of every beat first, then engine.output on the projected texts."""
        self._require("published")
        prepared, candidate = self.container.prepared, self.container.candidate
        if prepared is None or candidate is None:
            raise RuntimeError("Presentation requires published turn")
        move = prepared.move
        self.container.result = await presenting.run(
            PresentInput(
                candidate,
                tuple(self.container.beats),
                self.container.stop_reason,
                EffectiveInputView(move.texts.speech, move.texts.thought, move.texts.action),
                self.container.compaction_summary,
                tuple(move.transformed_fields),
            ),
            output_filter=output_filter
            if output_filter is not None
            else _PassThroughOutputFilter(),
            new_operation_id=new_operation_id,
        )
        self.container.stage = "presented"
        return self

    def materialize(self) -> TurnResult:
        self._require("presented")
        if self.container.result is None:
            raise RuntimeError("Turn execution has not produced a result")
        return self.container.result
