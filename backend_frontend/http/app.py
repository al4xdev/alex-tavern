import asyncio
import json
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import replace

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend_frontend.sessions.reader.contracts import ReaderStateDocument
from backend_frontend.sessions.reader.encode import encode as encode_reader_state
from backend_logic.catalog.presets.contracts import PresetName, PresetView
from backend_logic.catalog.presets.read.contracts import Input as PresetReadInput
from backend_logic.catalog.presets.read.run import run as read_preset
from backend_logic.catalog.scenarios.contracts import PhysicalEntityDefinition
from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts
from backend_logic.runtime.application.capture.run import run as capture_model_binding
from backend_logic.runtime.application.contracts import ModelBinding, RuntimeState
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as run_model
from backend_logic.sessions.compaction.complete.contracts import (
    AfterCommitContext as CompactionAfterCommitContext,
)
from backend_logic.sessions.compaction.manual.contracts import Input as ManualCompactInput
from backend_logic.sessions.compaction.manual.run import run as run_manual_compaction
from backend_logic.sessions.compaction.prepare.assemble.contracts import Draft as CompactionDraft
from backend_logic.sessions.compaction.prepare.contracts import Compacted, Report
from backend_logic.sessions.compaction.prepare.progress.contracts import (
    Event as CompactionProgressEvent,
)
from backend_logic.sessions.compaction.prepare.progress.contracts import (
    Sink as CompactionProgressSink,
)
from backend_logic.sessions.compaction.prepare.request.contracts import (
    Settings as CompactionSettings,
)
from backend_logic.sessions.compaction.restore.contracts import (
    AfterCommitContext as RestoreAfterCommitContext,
)
from backend_logic.sessions.compaction.restore.contracts import ConflictContext
from backend_logic.sessions.compaction.restore.contracts import Input as RestoreCompactionInput
from backend_logic.sessions.compaction.restore.contracts import (
    Restored as RestoreRestored,
)
from backend_logic.sessions.compaction.restore.run import run as run_restore_compaction
from backend_logic.sessions.delete.contracts import Input as DeleteInput
from backend_logic.sessions.delete.run import run as run_delete_session
from backend_logic.sessions.errors import (
    ConversationAlreadyStartedError,
    PresenceRevisionConflictError,
    PresentationUnavailableError,
    SessionNotFoundError,
)
from backend_logic.sessions.fork.contracts import Input as ForkInput
from backend_logic.sessions.fork.run import run as run_fork_session
from backend_logic.sessions.list.contracts import Input as ListInput
from backend_logic.sessions.list.run import run as run_list_sessions
from backend_logic.sessions.presence.set.contracts import Input as PresenceSetInput
from backend_logic.sessions.presence.set.run import run as run_set_presence
from backend_logic.sessions.presence.undo.contracts import Input as PresenceUndoInput
from backend_logic.sessions.presence.undo.contracts import (
    NotRestored as PresenceNotRestored,
)
from backend_logic.sessions.presence.undo.contracts import (
    Restored as PresenceRestored,
)
from backend_logic.sessions.presence.undo.run import run as run_undo_presence
from backend_logic.sessions.presentation.contracts import (
    RetainableOperation,
    RetainablePayload,
    encode_payload,
)
from backend_logic.sessions.presentation.retry.contracts import Input as RetryPresentationInput
from backend_logic.sessions.presentation.retry.run import run as run_retry_presentation
from backend_logic.sessions.reader.history.contracts import Input as HistoryInput
from backend_logic.sessions.reader.history.run import run as run_read_history
from backend_logic.sessions.reader.read.run import run as run_read_state
from backend_logic.sessions.setup.contracts import Input as SetupInput
from backend_logic.sessions.setup.contracts import PresetLookup
from backend_logic.sessions.setup.run import run as run_setup_session
from backend_logic.sessions.start.contracts import Input as StartInput
from backend_logic.sessions.start.contracts import ScenarioNotFoundError
from backend_logic.sessions.start.run import run as run_start_session
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.history_encode.run import run as run_history_encode
from backend_logic.sessions.state.load.run import run as run_load_state
from backend_logic.sessions.suggest.actions.contracts import Input as SuggestInput
from backend_logic.sessions.suggest.actions.run import run as run_suggest_actions
from backend_logic.sessions.turn.execute.contracts import (
    AutomaticCompactionSummary,
    TurnHooks,
)
from backend_logic.sessions.turn.execute.contracts import Input as TurnInput
from backend_logic.sessions.turn.execute.run import run as run_player_turn
from backend_logic.sessions.turn.input.contracts import InputTexts, Submission
from backend_logic.sessions.turn.settings.run import run as run_turn_settings
from backend_logic.sessions.undo.contracts import (
    AfterCommitContext as UndoAfterCommitContext,
)
from backend_logic.sessions.undo.contracts import Input as UndoInput
from backend_logic.sessions.undo.contracts import NothingToUndo, UndoContext
from backend_logic.sessions.undo.run import run as run_undo_turn
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.scene.contracts import Scene

from .contracts import (
    AppDependencies,
    CharacterBody,
    JsonValue,
    PlayerTurnBody,
    PresenceBody,
    SceneSpecBody,
    SetupBody,
    StartSessionBody,
)
from .diagnostics import register_diagnostics
from .secondary import register_secondary_routes
from .security import install_security


class _PassthroughOutputFilter:
    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        return initial


class _StorePresetCatalog:
    def __init__(self, *, runtime: RuntimeState) -> None:
        self._runtime = runtime
        self._assets = type(runtime.store)(runtime.paths.assets_root)

    async def read(self, name: PresetName) -> PresetView | None:
        try:
            return await read_preset(
                PresetReadInput(str(name)),
                store=self._runtime.store,
                assets=self._assets,
                locks=self._runtime.locks,
            )
        except FileNotFoundError:
            return None

    async def exists(self, preset_name: PresetName) -> bool:
        return (await self.read(preset_name)) is not None


class _NoopConflictResolvers:
    def owns(self, plugin_id: str) -> bool:
        return False

    async def resolve(
        self, plugin_id: str, namespace: JsonValue, context: ConflictContext
    ) -> JsonValue:
        return namespace


def _passthrough_output_filter() -> OutputFilter:
    return _PassthroughOutputFilter()


def _resolve_output_filter(deps: AppDependencies) -> OutputFilter:
    if deps.output_filter is not None:
        return deps.output_filter
    return _passthrough_output_filter()


class _BoundModelCall:
    def __init__(self, binding: ModelBinding) -> None:
        self._binding = binding

    async def __call__(self, request: ModelInput) -> CallOutput:
        return await run_model(request, binding=self._binding, sleep=asyncio.sleep)


def _model_call(deps: AppDependencies) -> _BoundModelCall:
    return _BoundModelCall(capture_model_binding(deps.runtime))


def _capture_active_config(runtime: RuntimeState) -> ActiveConfiguration:
    with runtime.config_lock:
        return runtime.current.active


def _reader_state_dict(doc: ReaderStateDocument) -> dict[str, JsonValue]:
    return {
        "session_id": doc["session_id"],
        "viewer": {"routingId": doc["viewer"]["routingId"], "label": doc["viewer"]["label"]},
        "actors": [
            {"routingId": actor["routingId"], "label": actor["label"]} for actor in doc["actors"]
        ],
        "pendingDecisions": [
            {
                "respondingTo": item["respondingTo"],
                "question": item["question"],
                "sourceRefs": list(item["sourceRefs"]),
            }
            for item in doc["pendingDecisions"]
        ],
        "revision": doc["revision"],
        "scene": {
            "location": doc["scene"]["location"],
            "time_of_day": doc["scene"]["time_of_day"],
            "present_characters": list(doc["scene"]["present_characters"]),
            "positions": dict(doc["scene"]["positions"]),
            "zones": {zone: list(reachable) for zone, reachable in doc["scene"]["zones"].items()},
        },
        "history": [
            {
                "turn_number": item["turn_number"],
                "speaker": item["speaker"],
                "speakerRoutingId": item["speakerRoutingId"],
                "content": item["content"],
                "content_type": item["content_type"],
                "audience": list(item["audience"]) if item["audience"] is not None else None,
                "audience_origin": item["audience_origin"],
                "input_transformed": item["input_transformed"],
            }
            for item in doc["history"]
        ],
        "tags": [
            {
                "entityKey": item["entityKey"],
                "dimension": item["dimension"],
                "value": item["value"],
                "knowledgeKind": item["knowledgeKind"],
                "sourceReference": item["sourceReference"],
            }
            for item in doc["tags"]
        ],
        "events": [
            {
                "occurrenceKey": item["occurrenceKey"],
                "sourceReference": item["sourceReference"],
                "sourceFront": item["sourceFront"],
                "eventKind": item["eventKind"],
                "content": item["content"],
                "audienceNames": list(item["audienceNames"]),
                "turn_number": item["turn_number"],
            }
            for item in doc["events"]
        ],
        "canUndo": doc["canUndo"],
        "compactionDepth": doc["compactionDepth"],
    }


def _encode_retained_payload(payload: RetainablePayload) -> dict[str, JsonValue]:
    encoded = encode_payload(payload)
    if isinstance(encoded, dict):
        return encoded
    raise RuntimeError("Encoded presentation payload must be a JSON object")


def _encode_compaction_summary(
    summary: AutomaticCompactionSummary,
) -> dict[str, JsonValue] | None:
    if summary is None:
        return None
    if isinstance(summary, Report):
        return {
            "status": summary.status,
            "compacted": False,
            "trigger": summary.trigger,
            "reason": summary.reason,
            "estimated_context_tokens": (
                int(summary.estimated_context) if summary.estimated_context is not None else None
            ),
            "threshold_tokens": int(summary.threshold) if summary.threshold is not None else None,
            "context_max": int(summary.context_max),
            "undo_depth": summary.undo_depth,
        }
    return {
        "status": "compacted",
        "compacted": True,
        "trigger": summary.trigger,
        "reason": None,
        "compaction_id": summary.compaction_id,
        "cutoff_turn_number": summary.cutoff_turn_number,
        "evicted_records": summary.evicted_records,
        "kept_records": summary.kept_records,
        "estimated_context_tokens": (
            int(summary.estimated_context) if summary.estimated_context is not None else None
        ),
        "threshold_tokens": int(summary.threshold) if summary.threshold is not None else None,
        "context_max": int(summary.context_max),
        "undo_depth": summary.undo_depth,
    }


def _encode_compact_response(result: Compacted | Report) -> dict[str, JsonValue]:
    """Source CompactResponse (main.py 472-485) for both manual branches."""
    if isinstance(result, Compacted):
        return {
            "compacted": True,
            "status": "compacted",
            "trigger": result.trigger,
            "compaction_id": result.compaction_id,
            "reason": None,
            "evicted_records": result.evicted_records,
            "kept_records": result.kept_records,
            "cutoff_turn_number": result.cutoff_turn_number,
            "estimated_context_tokens": (
                None if result.estimated_context is None else int(result.estimated_context)
            ),
            "threshold_tokens": None if result.threshold is None else int(result.threshold),
            "context_max": int(result.context_max),
            "undo_depth": result.undo_depth,
            "error": None,
        }
    return {
        "compacted": False,
        "status": result.status,
        "trigger": result.trigger,
        "compaction_id": None,
        "reason": result.reason,
        "evicted_records": None,
        "kept_records": None,
        "cutoff_turn_number": None,
        "estimated_context_tokens": (
            None if result.estimated_context is None else int(result.estimated_context)
        ),
        "threshold_tokens": None if result.threshold is None else int(result.threshold),
        "context_max": int(result.context_max),
        "undo_depth": result.undo_depth,
        "error": None,
    }


def _install_error_handlers(app: FastAPI) -> None:
    """Source main.py global handlers (153-232): same statuses and bodies."""

    @app.exception_handler(SessionNotFoundError)
    async def session_not_found(request: Request, exc: SessionNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={
                "error": "session_not_found",
                "detail": str(exc),
                "session_id": str(exc.session_id),
            },
        )

    @app.exception_handler(ConversationAlreadyStartedError)
    async def conversation_started(
        request: Request, exc: ConversationAlreadyStartedError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409, content={"code": "conversation_started", "message": str(exc)}
        )

    @app.exception_handler(PresentationUnavailableError)
    async def presentation_unavailable(
        request: Request, exc: PresentationUnavailableError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409, content={"error": "presentation_unavailable", "detail": str(exc)}
        )

    @app.exception_handler(PresenceRevisionConflictError)
    async def presence_conflict(
        request: Request, exc: PresenceRevisionConflictError
    ) -> JSONResponse:
        # Source routes map this ValueError subclass to 409 before the global handler.
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(ValueError)
    async def invalid_request(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=422, content={"error": "invalid_request", "detail": str(exc)}
        )


async def _noop_compaction_before_commit(draft: CompactionDraft) -> CompactionDraft:
    return draft


async def _noop_compaction_after_commit(context: CompactionAfterCommitContext) -> None:
    return None


async def _noop_restore_after_commit(context: RestoreAfterCommitContext) -> None:
    return None


async def _noop_undo_before_commit(state: SessionState, context: UndoContext) -> SessionState:
    return state


async def _noop_undo_after_commit(context: UndoAfterCommitContext) -> None:
    return None


# Source COMPACTION_KEEPALIVE_SECONDS: an SSE comment keeps idle proxies open.
_COMPACTION_KEEPALIVE_SECONDS = 15.0


class _ProgressQueue:
    """Source `publish`: a bounded queue that drops the OLDEST event when full."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[CompactionProgressEvent] = asyncio.Queue(maxsize=64)

    def accept(self, event: CompactionProgressEvent) -> None:
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(event)


def _encode_progress_frame(event: CompactionProgressEvent) -> str:
    payload: dict[str, JsonValue] = {
        "operation_id": event.operation_id,
        "sequence": event.sequence,
        "stage": event.stage,
        "completed_units": event.completed_units,
        "total_units": event.total_units,
        "agent": event.agent,
        "result": None if event.result is None else _encode_compact_response(event.result),
        "error_type": event.error_type,
    }
    return f"event: {event.stage}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def _compaction_event_stream(
    compaction: Callable[
        [CompactionProgressSink | None], Coroutine[object, object, Compacted | Report]
    ],
) -> AsyncIterator[str]:
    """Source main._compaction_event_stream: forward measured progress until a terminal
    stage; if none arrived, emit the terminal fallback frame; cancel on disconnect."""
    progress = _ProgressQueue()
    operation = asyncio.create_task(compaction(progress))
    saw_terminal = False
    try:
        while not saw_terminal:
            if operation.done() and progress.queue.empty():
                break
            try:
                event = await asyncio.wait_for(
                    progress.queue.get(), timeout=_COMPACTION_KEEPALIVE_SECONDS
                )
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            yield _encode_progress_frame(event)
            saw_terminal = event.stage in {"completed", "skipped", "failed"}
        try:
            result = await operation
        except Exception:
            if not saw_terminal:
                raise
        else:
            if not saw_terminal:
                stage = "completed" if isinstance(result, Compacted) else "skipped"
                fallback: dict[str, JsonValue] = {
                    "operation_id": "",
                    "sequence": 1,
                    "stage": stage,
                    "completed_units": 0,
                    "total_units": 0,
                    "result": _encode_compact_response(result),
                    "error_type": None,
                }
                yield f"event: {stage}\ndata: {json.dumps(fallback)}\n\n"
    finally:
        if not operation.done():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)


def _characters_from_body(characters: dict[str, CharacterBody]) -> dict[ActorId, Character]:
    """Source dict_to_character over the nested {mind, body} wire shape."""
    return {
        ActorId(actor_id): Character(
            mind=Mind(
                name=spec.mind.name,
                personality=spec.mind.personality,
                knowledge=list(spec.mind.knowledge),
                current_mood=spec.mind.current_mood,
            ),
            body=Body(
                name=spec.body.name,
                physical_description=spec.body.physical_description,
                outfit=spec.body.outfit,
            ),
        )
        for actor_id, spec in characters.items()
    }


def _scene_from_body(scene: SceneSpecBody) -> Scene:
    return Scene(
        location=scene.location,
        time_of_day=scene.time_of_day,
        present_characters=[
            "Player" if item == "Player" else ActorId(item) for item in scene.present_characters
        ],
        physical_facts=dict(scene.physical_facts),
        zones={zone: list(targets) for zone, targets in scene.zones.items()},
        positions={ActorId(k): v for k, v in scene.positions.items()},
    )


def create_app(deps: AppDependencies) -> FastAPI:
    app = FastAPI(title="Alex Tavern", version=deps.version)
    install_security(app, deps)
    _install_error_handlers(app)
    assets_store = type(deps.runtime.store)(deps.runtime.paths.assets_root)
    preset_catalog = _StorePresetCatalog(runtime=deps.runtime)

    @app.get("/health")
    async def health() -> dict[str, JsonValue]:
        return {"status": "ok"}

    @app.get("/version")
    async def version() -> dict[str, JsonValue]:
        return {"version": deps.version}

    @app.get("/sessions")
    async def list_sessions() -> list[JsonValue]:
        # Source returns the bare summary array (sessions-modal.js reads it directly).
        summaries = run_list_sessions(ListInput(), store=deps.runtime.store)
        return [
            {
                "session_id": item.session_id,
                "characters": [{"name": ch.name} for ch in item.characters],
                "scene_location": item.scene_location,
                "turn_count": item.turn_count,
                "created_at": item.created_at,
                "revision": item.revision,
                "compaction_depth": item.compaction_depth,
                "schema_version": item.schema_version,
                "compatible": item.compatible,
            }
            for item in summaries
        ]

    @app.post("/session/start")
    async def start_session(body: StartSessionBody) -> dict[str, JsonValue]:
        # Pure wire adaptation: scenario/default resolution belongs to sessions.start.
        characters: dict[ActorId, Character] | None = (
            None if body.characters is None else _characters_from_body(body.characters)
        )
        scene: Scene | None = None if body.scene is None else _scene_from_body(body.scene)
        physical_entities: list[PhysicalEntityDefinition] | None = (
            None
            if body.physical_entities is None
            else [
                PhysicalEntityDefinition(
                    entity_id=entity.entity_id,
                    key=entity.key,
                    kind=entity.kind,
                    scene_key=entity.scene_key,
                    dimensions=dict(entity.dimensions),
                )
                for entity in body.physical_entities
            ]
        )
        try:
            session_id = await run_start_session(
                StartInput(
                    characters=characters,
                    scene=scene,
                    controlled_character_id=(
                        None
                        if body.controlled_character_id is None
                        else ActorId(body.controlled_character_id)
                    ),
                    narrator_directives=body.narrator_directives,
                    scenario_name=body.scenario_name,
                    character_preset_ids={
                        ActorId(actor_id): PresetName(preset_name)
                        for actor_id, preset_name in body.character_preset_ids.items()
                    },
                    physical_entities=physical_entities,
                ),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
                assets=assets_store,
                presets=preset_catalog,
                new_session_id=lambda: SessionId(deps.new_session_id()),
                now=deps.clock,
                warning_log=deps.events,
            )
        except ScenarioNotFoundError as error:
            # Source main.py:512: plain HTTPException 404 with this exact detail.
            raise HTTPException(status_code=404, detail=str(error)) from None
        except ValueError as error:
            # Source start_session raises its own 422 {"detail"} for every scenario,
            # preset and cast error, not the global invalid_request body.
            raise HTTPException(status_code=422, detail=str(error)) from error
        reader_state = await run_read_state(
            session_id,
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            output_filter=_resolve_output_filter(deps),
            new_operation_id=deps.new_operation_id,
        )
        return {
            "session_id": str(session_id),
            "state": _reader_state_dict(encode_reader_state(reader_state)),
        }

    @app.post("/session/{session_id}/fork")
    async def fork_session(session_id: str) -> dict[str, JsonValue]:
        forked_id = await run_fork_session(
            ForkInput(session_id=SessionId(session_id)),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            new_session_id=lambda: SessionId(deps.new_session_id()),
        )
        if forked_id is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return {"session_id": str(forked_id)}

    @app.delete("/session/{session_id}")
    async def delete_session(session_id: str) -> dict[str, JsonValue]:
        deleted = await run_delete_session(
            DeleteInput(session_id=SessionId(session_id)),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Session not found")
        return {"deleted": True}

    @app.post("/session/{session_id}/turn")
    async def player_turn(session_id: str, body: PlayerTurnBody) -> dict[str, JsonValue]:
        effective_input_filter = (
            deps.turn_hooks.input_filter
            if deps.turn_hooks.input_filter is not None
            else deps.input_filter
        )
        effective_output_filter = (
            deps.turn_hooks.output_filter
            if deps.turn_hooks.output_filter is not None
            else _resolve_output_filter(deps)
        )
        # turn.execute projects every beat for the reader, then runs engine.output on
        # the projected texts under the turn lock (source `_present_output`).
        hooks: TurnHooks = replace(
            deps.turn_hooks,
            input_filter=effective_input_filter,
            output_filter=effective_output_filter,
        )
        sid = SessionId(session_id)
        result = await run_player_turn(
            TurnInput(
                session_id=sid,
                submission=Submission(
                    texts=InputTexts(
                        speech=body.speech,
                        thought=body.thought,
                        action=body.action,
                        event=body.event,
                    ),
                    force_speaker=body.force_speaker,
                    skip=body.skip,
                    audience=tuple(body.audience) if body.audience is not None else None,
                    responding_to=body.responding_to,
                ),
                # One configuration snapshot per request, like source Runner.config reads.
                settings=run_turn_settings(_capture_active_config(deps.runtime)),
            ),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            call=_model_call(deps),
            clock=deps.clock,
            new_operation_id=deps.new_operation_id,
            hooks=hooks,
            sinks=deps.turn_sinks,
        )
        effective_input: dict[str, JsonValue] | None = (
            {
                "speech": result.effective_input.speech,
                "thought": result.effective_input.thought,
                "action": result.effective_input.action,
            }
            if result.effective_input is not None
            else None
        )
        return {
            "narration": result.narration,
            "character_responses": [
                {
                    "character_id": str(item.character_id),
                    "speaker": item.speaker,
                    "speech": item.speech,
                    "thought": item.thought,
                    "action_intent": item.action_intent,
                }
                for item in result.character_responses
            ],
            "next_speakers": [str(speaker) for speaker in result.next_speakers],
            "beats": [
                {
                    "narration": beat.narration,
                    "character_responses": [
                        {
                            "character_id": str(item.character_id),
                            "speaker": item.speaker,
                            "speech": item.speech,
                            "thought": item.thought,
                            "action_intent": item.action_intent,
                        }
                        for item in beat.character_responses
                    ],
                    "next_speakers": [str(speaker) for speaker in beat.next_speakers],
                    "turn_number": beat.turn_number,
                }
                for beat in result.beats
            ],
            "burst_stop_reason": result.burst_stop_reason.value,
            "turn_number": result.turn_number,
            "effective_input": effective_input,
            "transformed_fields": list(result.transformed_fields),
            "automatic_compaction": _encode_compaction_summary(result.automatic_compaction),
            "error": None,
        }

    @app.post("/session/{session_id}/suggest")
    async def suggest_actions(session_id: str) -> dict[str, JsonValue]:
        active = _capture_active_config(deps.runtime)
        provider_settings = active.provider.settings
        payload = await run_suggest_actions(
            SuggestInput(
                session_id=SessionId(session_id),
                output_tokens=provider_settings.max_tokens_character,
                context_max=provider_settings.context_max,
                max_sentences=int(provider_settings.character_max_sentences),
            ),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            call=_model_call(deps),
            output_filter=_resolve_output_filter(deps),
            new_operation_id=deps.new_operation_id,
        )
        # Source SuggestResponse always carries `error` (null on success).
        return {**_encode_retained_payload(payload), "error": None}

    @app.post("/session/{session_id}/compact", response_model=None)
    async def compact_session(session_id: str, request: Request) -> Response | dict[str, JsonValue]:
        active = _capture_active_config(deps.runtime)
        provider_settings = active.provider.settings

        async def compaction(sink: CompactionProgressSink | None) -> Compacted | Report:
            return await run_manual_compaction(
                ManualCompactInput(
                    session_id=SessionId(session_id),
                    settings=CompactionSettings(
                        keep_recent=active.application.compaction.keep_recent_turns,
                        context_max=provider_settings.context_max,
                        output_tokens=provider_settings.summarizer_max_tokens,
                    ),
                ),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
                call=_model_call(deps),
                before_commit=_noop_compaction_before_commit,
                after_commit=_noop_compaction_after_commit,
                log=deps.events,
                encode=run_history_encode,
                clock=deps.clock,
                sink=sink,
            )

        if "text/event-stream" not in request.headers.get("accept", "").lower():
            return _encode_compact_response(await compaction(None))
        sid = SessionId(session_id)
        async with deps.runtime.locks.session(sid):
            exists = run_load_state(sid, store=deps.runtime.store).state is not None
        if not exists:
            raise HTTPException(status_code=404, detail="Session not found")
        return StreamingResponse(
            _compaction_event_stream(compaction),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/session/{session_id}/restore_compaction", response_model=None)
    async def restore_compaction(session_id: str) -> Response | dict[str, JsonValue]:
        result = await run_restore_compaction(
            RestoreCompactionInput(session_id=SessionId(session_id)),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            resolvers=_NoopConflictResolvers(),
            after_commit=_noop_restore_after_commit,
            log=deps.events,
        )
        # Source RestoreCompactionResponse; unresolved plugin conflicts answer 409.
        if isinstance(result, RestoreRestored):
            return {
                "restored": True,
                "undone": True,
                "compaction_id": result.compaction_id,
                "reason": None,
                "history_length": result.history_length,
                "restored_records": result.restored_records,
                "preserved_through_turn": result.preserved_through_turn,
                "remaining_undo_depth": result.remaining_undo_depth,
                "plugin_conflicts": [],
                "error": None,
            }
        conflicts: list[JsonValue] = list(result.plugin_conflicts or ())
        payload: dict[str, JsonValue] = {
            "restored": False,
            "undone": False,
            "compaction_id": None,
            "reason": result.reason,
            "history_length": None,
            "restored_records": None,
            "preserved_through_turn": None,
            "remaining_undo_depth": result.remaining_undo_depth,
            "plugin_conflicts": conflicts,
            "error": None,
        }
        if conflicts:
            return JSONResponse(status_code=409, content=payload)
        return payload

    @app.post("/session/{session_id}/undo")
    async def undo_turn(session_id: str) -> dict[str, JsonValue]:
        result = await run_undo_turn(
            UndoInput(session_id=SessionId(session_id)),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            before_commit=_noop_undo_before_commit,
            after_commit=_noop_undo_after_commit,
            log=deps.events,
            output_filter=_resolve_output_filter(deps),
            new_operation_id=deps.new_operation_id,
        )
        if isinstance(result, NothingToUndo):
            return {"undone": False}
        return {"undone": True, "state": _reader_state_dict(encode_reader_state(result.state))}

    @app.post("/session/{session_id}/presence")
    async def set_presence(session_id: str, body: PresenceBody) -> dict[str, JsonValue]:
        result = await run_set_presence(
            PresenceSetInput(
                session_id=SessionId(session_id),
                present_characters=list(body.present_characters),
                expected_revision=body.expected_revision,
            ),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            clock=deps.clock,
            new_edit_id=deps.new_operation_id,
            log=deps.events,
        )
        return {
            "changed": result.changed,
            "present_characters": [str(item) for item in result.present_characters],
            "revision": result.revision,
            "edit_id": result.edit_id,
        }

    @app.post("/session/{session_id}/presence/undo")
    async def undo_presence(session_id: str) -> dict[str, JsonValue]:
        result = await run_undo_presence(
            PresenceUndoInput(session_id=SessionId(session_id)),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            log=deps.events,
        )
        if isinstance(result, PresenceRestored):
            return {
                "restored": True,
                "present_characters": [str(item) for item in result.present_characters],
                "revision": result.revision,
                "remaining_undo_depth": result.remaining_undo_depth,
            }
        assert isinstance(result, PresenceNotRestored)
        return {
            "restored": False,
            "reason": result.reason,
            "remaining_undo_depth": result.remaining_undo_depth,
        }

    @app.get("/session/{session_id}/state")
    async def get_state(session_id: str) -> dict[str, JsonValue]:
        reader_state = await run_read_state(
            SessionId(session_id),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            output_filter=_resolve_output_filter(deps),
            new_operation_id=deps.new_operation_id,
        )
        return _reader_state_dict(encode_reader_state(reader_state))

    @app.get("/session/{session_id}/history")
    async def get_history(session_id: str, limit: int = 50) -> list[JsonValue]:
        history_items = await run_read_history(
            HistoryInput(session_id=SessionId(session_id), limit=limit),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            output_filter=_resolve_output_filter(deps),
            new_operation_id=deps.new_operation_id,
        )
        return [
            {
                "turn_number": item.turn_number,
                "speaker": item.speaker,
                "speakerRoutingId": (
                    str(item.speaker_routing_id) if item.speaker_routing_id is not None else None
                ),
                "content": item.content,
                "content_type": item.content_type,
                "audience": list(item.audience) if item.audience is not None else None,
                "audience_origin": item.audience_origin,
                "input_transformed": item.input_transformed,
            }
            for item in history_items
        ]

    @app.put("/session/{session_id}/setup")
    async def update_setup(session_id: str, body: SetupBody) -> dict[str, JsonValue]:
        # Source SessionSetupUpdateRequest: the full editable snapshot plus the
        # revision the editor loaded; the logical run rejects a stale revision.
        presets: PresetLookup = (
            deps.preset_lookup if deps.preset_lookup is not None else preset_catalog
        )
        try:
            output = await run_setup_session(
                SetupInput(
                    session_id=SessionId(session_id),
                    characters=_characters_from_body(body.characters),
                    scene=_scene_from_body(body.scene),
                    narrator_directives=body.narrator_directives,
                    character_preset_ids={
                        ActorId(actor_id): PresetName(preset_name)
                        for actor_id, preset_name in body.character_preset_ids.items()
                    },
                    controlled_character_id=ActorId(body.controlled_character_id),
                    expected_revision=body.expected_revision,
                ),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
                presets=presets,
                log=deps.events,
                output_filter=_resolve_output_filter(deps),
                new_operation_id=deps.new_operation_id,
            )
        except PresenceRevisionConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {
            "changed": output.changed,
            "state": _reader_state_dict(encode_reader_state(output.state)),
        }

    @app.get("/session/{session_id}/presentation/{operation}")
    async def retry_presentation(
        session_id: str,
        operation: RetainableOperation,
        operation_id: str,
    ) -> dict[str, JsonValue]:
        payload = await run_retry_presentation(
            RetryPresentationInput(
                session_id=SessionId(session_id),
                operation=operation,
                operation_id=operation_id,
            ),
            store=deps.runtime.store,
            locks=deps.runtime.locks,
            output_filter=_resolve_output_filter(deps),
            new_operation_id=deps.new_operation_id,
        )
        return _encode_retained_payload(payload)

    register_secondary_routes(app, deps)
    register_diagnostics(app, deps)
    if deps.static_dir is not None and deps.static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(deps.static_dir), html=True), name="static")
    return app
