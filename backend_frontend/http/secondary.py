import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, NoReturn
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.avatar.contracts import Input as PresetAvatarInput
from backend_logic.catalog.presets.avatar.run import run as run_read_preset_avatar
from backend_logic.catalog.presets.contracts import (
    AvatarDefinition,
    AvatarReference,
    PresetSummary,
    PresetView,
)
from backend_logic.catalog.presets.delete.contracts import Input as PresetDeleteInput
from backend_logic.catalog.presets.delete.run import run as run_delete_preset
from backend_logic.catalog.presets.errors import PresetConflictError, PresetValidationError
from backend_logic.catalog.presets.list.run import run as run_list_presets
from backend_logic.catalog.presets.read.contracts import Input as PresetReadInput
from backend_logic.catalog.presets.read.run import run as run_read_preset
from backend_logic.catalog.presets.save.contracts import Input as PresetSaveInput
from backend_logic.catalog.presets.save.run import run as run_save_preset
from backend_logic.catalog.scenarios.contracts import (
    PhysicalEntityDefinition,
    ScenarioDefinition,
    SceneDefinition,
)
from backend_logic.catalog.scenarios.defaults.contracts import Input as ScenarioDefaultsInput
from backend_logic.catalog.scenarios.defaults.run import run as run_scenario_defaults
from backend_logic.catalog.scenarios.delete.contracts import Input as ScenarioDeleteInput
from backend_logic.catalog.scenarios.delete.run import run as run_delete_scenario
from backend_logic.catalog.scenarios.list.contracts import Input as ScenarioListInput
from backend_logic.catalog.scenarios.list.run import run as run_list_scenarios
from backend_logic.catalog.scenarios.read.contracts import Input as ScenarioReadInput
from backend_logic.catalog.scenarios.read.run import run as run_read_scenario
from backend_logic.catalog.scenarios.save.contracts import Input as ScenarioSaveInput
from backend_logic.catalog.scenarios.save.run import run as run_save_scenario
from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.journal.contracts import ReadInput as PluginJournalReadInput
from backend_logic.plugins.journal.run import run as run_plugin_journal
from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts
from backend_logic.runtime.application.capture.run import run as capture_model_binding
from backend_logic.runtime.application.configure.contracts import ChangeError
from backend_logic.runtime.application.configure.contracts import Input as ConfigureInput
from backend_logic.runtime.application.configure.run import run as run_configure_application
from backend_logic.runtime.application.contracts import (
    ModelBinding,
    RuntimeState,
    RuntimeUnavailableError,
)
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.public.run import run as run_public_config
from backend_logic.runtime.config.update.contracts import UpdateError
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as run_model
from backend_logic.sessions.diagnostics.debug_log.contracts import Input as DebugLogInput
from backend_logic.sessions.diagnostics.debug_log.run import run as run_debug_log
from backend_logic.sessions.errors import SessionNotFoundError
from backend_logic.sessions.openings.contracts import Input as OpeningsInput
from backend_logic.sessions.openings.run import run as run_suggest_openings
from backend_logic.sessions.presentation.contracts import RetainablePayload, encode_payload
from backend_logic.sessions.reader.avatars.contracts import Input as ReaderAvatarsInput
from backend_logic.sessions.reader.avatars.contracts import (
    PortraitInvalidError,
    PortraitUnavailableError,
)
from backend_logic.sessions.reader.avatars.run import run as run_reader_avatars
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.encode.run import run as run_encode_state
from backend_logic.sessions.state.load.run import run as run_load_state
from backend_logic.world.characters.contracts import ActorId

from .contracts import (
    AppDependencies,
    JsonValue,
    PresetPutBody,
    StartSessionBody,
)


class _PassthroughOutputFilter:
    async def filter(self, initial: OutputTexts, *, context: OutputContext) -> OutputTexts:
        return initial


class _BoundModelCall:
    def __init__(self, binding: ModelBinding) -> None:
        self._binding = binding

    async def __call__(self, request: ModelInput) -> CallOutput:
        return await run_model(request, binding=self._binding, sleep=asyncio.sleep)


class _PresetClock:
    def __init__(self, clock: Callable[[], str]) -> None:
        self._clock = clock

    def now(self) -> datetime:
        parsed = datetime.fromisoformat(self._clock())
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)


def _resolve_output_filter(deps: AppDependencies) -> OutputFilter:
    if deps.output_filter is not None:
        return deps.output_filter
    return _PassthroughOutputFilter()


def _model_call(deps: AppDependencies) -> _BoundModelCall:
    return _BoundModelCall(capture_model_binding(deps.runtime))


def _capture_active_config(runtime: RuntimeState) -> ActiveConfiguration:
    with runtime.config_lock:
        return runtime.current.active


def _encode_retained_payload(payload: RetainablePayload) -> dict[str, JsonValue]:
    encoded = encode_payload(payload)
    if isinstance(encoded, dict):
        return encoded
    raise RuntimeError("Encoded presentation payload must be a JSON object")


def _raise_http_error(error: Exception) -> NoReturn:
    if isinstance(error, SessionNotFoundError):
        # The app-level source handler owns the {error, detail, session_id} body.
        raise error
    if isinstance(error, FileNotFoundError):
        # OS errors carry absolute paths; never put them on the wire.
        raise HTTPException(status_code=404, detail="Not found") from None
    if isinstance(error, ConfigError):
        # Source: config validation answers 422 with its message.
        raise HTTPException(status_code=422, detail=str(error)) from error
    if isinstance(error, ValueError):
        # The app-level source handler answers 422 {error: invalid_request, detail}.
        raise error
    if isinstance(error, RuntimeUnavailableError):
        raise HTTPException(status_code=503, detail=str(error)) from error
    if isinstance(error, (ChangeError, UpdateError)):
        cause = error.__cause__
        if isinstance(cause, UpdateError):
            cause = cause.__cause__
        if isinstance(cause, (ConfigError, ValueError)):
            raise HTTPException(status_code=422, detail=str(cause)) from error
        if isinstance(cause, RuntimeUnavailableError):
            raise HTTPException(status_code=503, detail=str(cause)) from error
        raise HTTPException(status_code=500, detail=str(error)) from error
    raise error


def _public_config_payload(runtime: RuntimeState) -> dict[str, JsonValue]:
    """Source public_config: the config owner's verified public projection."""
    with runtime.config_lock:
        stored = runtime.current.stored
    public = run_public_config(stored)
    providers: dict[str, JsonValue] = {
        str(name): dict(document) for name, document in public["providers"].items()
    }
    return {
        "schema_version": public["schema_version"],
        "active_provider": str(public["active_provider"]),
        "providers": providers,
        "language": public["language"],
        "compaction_keep_recent_turns": int(public["compaction_keep_recent_turns"]),
        "automatic_compaction_enabled": public["automatic_compaction_enabled"],
        "automatic_compaction_threshold_percent": int(
            public["automatic_compaction_threshold_percent"]
        ),
        "auto_event_enabled": public["auto_event_enabled"],
        "auto_event_base_probability": float(public["auto_event_base_probability"]),
        "auto_event_growth_per_quiet_turn": float(public["auto_event_growth_per_quiet_turn"]),
        "auto_event_max_probability": float(public["auto_event_max_probability"]),
        "autonomous_burst_max_beats": int(public["autonomous_burst_max_beats"]),
        "roteiro_enabled": public["roteiro_enabled"],
        "character_roteiro_alignment_enabled": public["character_roteiro_alignment_enabled"],
    }


def _encode_preset_avatar(avatar: AvatarReference | None) -> JsonValue:
    """Source presets._public avatar: metadata plus the revisioned URL, never bytes."""
    if avatar is None:
        return None
    return {
        "media_type": avatar.media_type,
        "sha256": avatar.sha256,
        "size": avatar.size,
        "url": f"/presets/{avatar.preset_name}/avatar?v={avatar.revision}",
    }


def _encode_preset_view(view: PresetView) -> dict[str, JsonValue]:
    """Source presets._public: stored document keys, then builtin and avatar."""
    return {
        "schema_version": view.schema_version,
        "preset_name": str(view.preset_name),
        "character": {
            "mind": {
                "name": view.character.mind.name,
                "personality": view.character.mind.personality,
                "knowledge": list(view.character.mind.knowledge),
                "current_mood": view.character.mind.current_mood,
            },
            "body": {
                "name": view.character.body.name,
                "physical_description": view.character.body.physical_description,
                "outfit": view.character.body.outfit,
            },
        },
        "revision": view.revision,
        "created_at": view.created_at.isoformat(),
        "updated_at": view.updated_at.isoformat(),
        "builtin": view.origin == "builtin",
        "avatar": _encode_preset_avatar(view.avatar),
    }


def _encode_preset_summary(summary: PresetSummary) -> JsonValue:
    """Source presets.list_presets entry."""
    return {
        "preset_name": str(summary.preset_name),
        "display_name": summary.display_name,
        "revision": summary.revision,
        "updated_at": summary.updated_at.isoformat(),
        "avatar": _encode_preset_avatar(summary.avatar),
        "builtin": summary.origin == "builtin",
    }


def _raise_preset_error(error: Exception) -> NoReturn:
    """Source preset routes: {code, message} detail, 409 conflict / 422 validation."""
    if isinstance(error, PresetConflictError):
        raise HTTPException(
            status_code=409, detail={"code": error.code, "message": str(error)}
        ) from error
    if isinstance(error, PresetValidationError):
        raise HTTPException(
            status_code=422, detail={"code": error.code, "message": str(error)}
        ) from error
    _raise_http_error(error)


def _encode_scenario_definition(definition: ScenarioDefinition) -> dict[str, JsonValue]:
    characters: dict[str, JsonValue] | None = None
    if definition.characters is not None:
        characters = {
            actor_id: {
                "mind": {
                    "name": char.mind.name,
                    "personality": char.mind.personality,
                    "knowledge": list(char.mind.knowledge),
                    "current_mood": char.mind.current_mood,
                },
                "body": {
                    "name": char.body.name,
                    "physical_description": char.body.physical_description,
                    "outfit": char.body.outfit,
                },
            }
            for actor_id, char in definition.characters.items()
        }

    scene: dict[str, JsonValue] | None = None
    if definition.scene is not None:
        scene = {
            "location": definition.scene.location,
            "time_of_day": definition.scene.time_of_day,
            "present_characters": list(definition.scene.present_characters),
            "physical_facts": dict(definition.scene.physical_facts),
        }
        # Ref returns the scenario document verbatim: an unauthored graph stays absent.
        if definition.scene.zones is not None:
            scene["zones"] = {k: list(v) for k, v in definition.scene.zones.items()}
        if definition.scene.positions is not None:
            scene["positions"] = dict(definition.scene.positions)

    physical_entities: list[JsonValue] | None = None
    if definition.physical_entities is not None:
        physical_entities = [
            {
                "entity_id": entity.entity_id,
                "key": entity.key,
                "kind": entity.kind,
                "scene_key": entity.scene_key,
                "dimensions": {str(k): v for k, v in entity.dimensions.items()},
            }
            for entity in definition.physical_entities
        ]

    # Source serves the stored scenario document itself (saved with exclude_none), so an
    # omitted optional is absent rather than null and the lookup name is not a field.
    document: dict[str, JsonValue] = {
        "scenario_name": definition.scenario_name,
        "controlled_character_id": definition.controlled_character_id,
        "narrator_directives": definition.narrator_directives,
        "character_preset_ids": dict(definition.character_preset_ids),
        "characters": characters,
        "scene": scene,
        "physical_entities": physical_entities,
    }
    return {key: value for key, value in document.items() if value is not None}


def register_secondary_routes(app: FastAPI, deps: AppDependencies) -> None:
    assets_store = type(deps.runtime.store)(deps.runtime.paths.assets_root)

    @app.get("/bootstrap")
    async def bootstrap() -> dict[str, JsonValue]:
        return {"access_token": deps.access_token}

    @app.post("/session/{session_id}/opening-suggestions")
    async def opening_suggestions(session_id: str) -> dict[str, JsonValue]:
        try:
            active = _capture_active_config(deps.runtime)
            provider_settings = active.provider.settings
            payload = await run_suggest_openings(
                OpeningsInput(
                    session_id=SessionId(session_id),
                    output_tokens=provider_settings.max_tokens_narrator,
                ),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
                call=_model_call(deps),
                output_filter=_resolve_output_filter(deps),
                new_operation_id=deps.new_operation_id,
            )
            return _encode_retained_payload(payload)
        except Exception as error:
            _raise_http_error(error)

    @app.get("/session/{session_id}/setup")
    async def get_setup(session_id: str) -> JSONResponse:
        try:
            sid = SessionId(session_id)
            async with deps.runtime.locks.session(sid):
                loaded = run_load_state(sid, store=deps.runtime.store)
            if loaded.state is None:
                raise SessionNotFoundError(sid)
            encoded_bytes = run_encode_state(loaded.state).data
            encoded: object = json.loads(encoded_bytes.decode("utf-8"))
            if isinstance(encoded, dict):
                encoded.pop("history", None)
            return JSONResponse(encoded, headers={"Cache-Control": "no-store"})
        except Exception as error:
            _raise_http_error(error)

    @app.get("/session/{session_id}/debug_log")
    async def get_debug_log(
        session_id: str, limit: Annotated[int, Query(ge=1, le=1000)] = 200
    ) -> JSONResponse:
        try:
            output = await run_debug_log(
                DebugLogInput(SessionId(session_id), limit),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
            )
            entries: list[JsonValue] = list(output.entries)
            return JSONResponse(entries, headers={"Cache-Control": "no-store"})
        except Exception as error:
            _raise_http_error(error)

    @app.get("/config")
    async def get_config() -> JSONResponse:
        try:
            return JSONResponse(
                _public_config_payload(deps.runtime),
                headers={"Cache-Control": "no-store"},
            )
        except Exception as error:
            _raise_http_error(error)

    @app.put("/config")
    async def update_config(body: dict[str, JsonValue]) -> JSONResponse:
        # Source put_runtime_config passes the submitted document to the config owner,
        # which keeps blank secrets and validates; this adapter does not merge fields.
        try:
            run_configure_application(ConfigureInput(submission=body), runtime=deps.runtime)
            return JSONResponse(
                _public_config_payload(deps.runtime),
                headers={"Cache-Control": "no-store"},
            )
        except Exception as error:
            _raise_http_error(error)

    @app.get("/presets")
    async def list_presets() -> dict[str, JsonValue]:
        try:
            summaries = await run_list_presets(
                deps.runtime.store, assets=assets_store, locks=deps.runtime.locks
            )
            presets: list[JsonValue] = [_encode_preset_summary(item) for item in summaries]
            return {"schema_version": 1, "presets": presets}
        except Exception as error:
            _raise_preset_error(error)

    @app.get("/presets/{name}")
    async def get_preset(name: str) -> dict[str, JsonValue]:
        try:
            view = await run_read_preset(
                PresetReadInput(name=name),
                store=deps.runtime.store,
                assets=assets_store,
                locks=deps.runtime.locks,
            )
            return _encode_preset_view(view)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Preset not found") from None
        except Exception as error:
            _raise_preset_error(error)

    @app.put("/presets/{name}")
    async def save_preset(name: str, body: PresetPutBody) -> dict[str, JsonValue]:
        try:
            character = CharacterDefinition(
                mind=MindDefinition(
                    name=body.character.mind.name,
                    personality=body.character.mind.personality,
                    knowledge=list(body.character.mind.knowledge),
                    current_mood=body.character.mind.current_mood,
                ),
                body=BodyDefinition(
                    name=body.character.body.name,
                    physical_description=body.character.body.physical_description,
                    outfit=body.character.body.outfit,
                ),
            )
            output = await run_save_preset(
                PresetSaveInput(
                    name=name,
                    character=character,
                    avatar=(
                        None
                        if body.avatar is None
                        else AvatarDefinition(
                            media_type=body.avatar.media_type,
                            data_base64=body.avatar.data_base64,
                        )
                    ),
                    expected_revision=body.expected_revision,
                    replace=body.replace,
                ),
                store=deps.runtime.store,
                assets=assets_store,
                locks=deps.runtime.locks,
                clock=_PresetClock(deps.clock),
            )
            return _encode_preset_view(output.view)
        except Exception as error:
            _raise_preset_error(error)

    @app.delete("/presets/{name}")
    async def delete_preset(
        name: str, expected_revision: Annotated[int, Query(ge=1)]
    ) -> dict[str, JsonValue]:
        try:
            output = await run_delete_preset(
                PresetDeleteInput(name=name, expected_revision=expected_revision),
                store=deps.runtime.store,
                assets=assets_store,
                locks=deps.runtime.locks,
            )
        except Exception as error:
            _raise_preset_error(error)
        if not output.removed:
            raise HTTPException(status_code=404, detail="Preset not found")
        return {"deleted": True}

    @app.get("/scenarios")
    async def list_scenarios() -> list[JsonValue]:
        try:
            output = run_list_scenarios(ScenarioListInput(data_root=deps.runtime.paths.data_root))
            return list(output.names)
        except Exception as error:
            _raise_http_error(error)

    @app.get("/scenarios/{name}")
    async def get_scenario(name: str) -> dict[str, JsonValue]:
        try:
            output = await run_read_scenario(
                ScenarioReadInput(name=name),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
            )
            return _encode_scenario_definition(output.definition)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Scenario '{name}' not found.") from None
        except Exception as error:
            _raise_http_error(error)

    @app.put("/scenarios/{name}")
    async def save_scenario(name: str, body: StartSessionBody) -> dict[str, JsonValue]:
        # Source put_scenario: the body IS a StartSessionRequest, stored without nulls.
        try:
            characters: dict[str, CharacterDefinition] | None = (
                None
                if body.characters is None
                else {
                    actor_id: CharacterDefinition(
                        mind=MindDefinition(
                            name=spec.mind.name,
                            personality=spec.mind.personality,
                            knowledge=list(spec.mind.knowledge),
                            current_mood=spec.mind.current_mood,
                        ),
                        body=BodyDefinition(
                            name=spec.body.name,
                            physical_description=spec.body.physical_description,
                            outfit=spec.body.outfit,
                        ),
                    )
                    for actor_id, spec in body.characters.items()
                }
            )
            scene: SceneDefinition | None = None
            if body.scene is not None:
                scene = SceneDefinition(
                    location=body.scene.location,
                    time_of_day=body.scene.time_of_day,
                    present_characters=list(body.scene.present_characters),
                    physical_facts=dict(body.scene.physical_facts),
                    zones={k: list(v) for k, v in body.scene.zones.items()},
                    positions=dict(body.scene.positions),
                )
            definition = ScenarioDefinition(
                controlled_character_id=body.controlled_character_id,
                characters=characters,
                scene=scene,
                narrator_directives=body.narrator_directives,
                scenario_name=body.scenario_name,
                character_preset_ids=dict(body.character_preset_ids),
                physical_entities=(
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
                ),
            )
            await run_save_scenario(
                ScenarioSaveInput(name=name, definition=definition),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
            )
            return {"saved": True}
        except ValueError as error:
            # Source put_scenario answers its own 422 {"detail"}, not invalid_request.
            raise HTTPException(status_code=422, detail=str(error)) from error
        except Exception as error:
            _raise_http_error(error)

    @app.delete("/scenarios/{name}")
    async def delete_scenario(name: str) -> dict[str, JsonValue]:
        try:
            output = await run_delete_scenario(
                ScenarioDeleteInput(name=name),
                store=deps.runtime.store,
                locks=deps.runtime.locks,
            )
            if not output.removed:
                raise HTTPException(status_code=404, detail=f"Scenario '{name}' not found.")
            return {"deleted": True}
        except Exception as error:
            _raise_http_error(error)

    @app.get("/plugins")
    async def list_plugins() -> dict[str, JsonValue]:
        if deps.plugin_host is None:
            return {"loaded": [], "failed": [], "disabled_for_boot": []}
        loaded: list[JsonValue] = [str(item) for item in sorted(deps.plugin_host.loaded)]
        failed: list[JsonValue] = [str(item) for item in sorted(deps.plugin_host.failed)]
        disabled: list[JsonValue] = [
            str(item) for item in sorted(deps.plugin_host.disabled_for_boot)
        ]
        return {
            "loaded": loaded,
            "failed": failed,
            "disabled_for_boot": disabled,
        }

    @app.get("/plugins/events")
    async def list_plugin_events(
        plugin_id: str | None = None, limit: int = 200
    ) -> dict[str, JsonValue]:
        try:
            output = run_plugin_journal(
                PluginJournalReadInput(
                    plugin_id=PluginId(plugin_id) if plugin_id is not None else None,
                    limit=limit,
                ),
                store=deps.runtime.store,
            )
            return {
                "events": [
                    {
                        "timestamp": event.timestamp,
                        "plugin_id": str(event.plugin_id),
                        "kind": event.kind,
                        "hook": event.hook,
                        "error_type": event.error_type,
                        "detail": event.detail,
                    }
                    for event in output.events
                ]
            }
        except Exception as error:
            _raise_http_error(error)

    @app.get("/scenario-defaults")
    async def get_scenario_defaults(name: str | None = None) -> dict[str, JsonValue]:
        try:
            output = run_scenario_defaults(
                ScenarioDefaultsInput(name=name),
                assets=assets_store,
            )
            return {
                "scenarios": list(output.available),
                "scenario": _encode_scenario_definition(output.definition),
            }
        except FileNotFoundError:
            raise HTTPException(
                status_code=404, detail=f"Default scenario '{name or ''}' not found."
            ) from None
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except Exception as error:
            _raise_http_error(error)

    @app.get("/commands")
    async def list_commands() -> dict[str, JsonValue]:
        return {"schema_version": 2, "commands": []}

    @app.post("/session/{session_id}/commands/{command_name}")
    async def execute_command(session_id: str, command_name: str) -> dict[str, JsonValue]:
        # Source Runner.execute_command resolves the command BEFORE the session; no
        # plugin command registry is bound in this composition, so none is available.
        raise HTTPException(
            status_code=404,
            detail={
                "code": "command_not_found",
                "message": f"Command /{command_name} is not available.",
                "field": None,
            },
        )

    @app.get("/session/{session_id}/avatars")
    async def list_session_avatars(session_id: str) -> JSONResponse:
        try:
            portraits = await run_reader_avatars(
                ReaderAvatarsInput(SessionId(session_id), None),
                store=deps.runtime.store,
                assets=assets_store,
                locks=deps.runtime.locks,
            )
        except PortraitInvalidError:
            raise HTTPException(status_code=422, detail="Portrait unavailable") from None
        avatars: list[JsonValue] = [
            {
                "routingId": str(portrait.actor_id),
                "url": f"/session/{session_id}/avatars/{quote(str(portrait.actor_id), safe='')}",
            }
            for portrait in portraits
        ]
        return JSONResponse({"avatars": avatars}, headers={"Cache-Control": "no-store"})

    @app.get("/session/{session_id}/avatars/{actor_id:path}")
    async def get_session_avatar(session_id: str, actor_id: str) -> Response:
        try:
            [portrait] = await run_reader_avatars(
                ReaderAvatarsInput(SessionId(session_id), ActorId(actor_id)),
                store=deps.runtime.store,
                assets=assets_store,
                locks=deps.runtime.locks,
            )
        except PortraitUnavailableError:
            raise HTTPException(status_code=404, detail="Portrait unavailable") from None
        except PortraitInvalidError:
            raise HTTPException(status_code=422, detail="Portrait unavailable") from None
        return Response(
            content=portrait.image.data,
            media_type=portrait.image.media_type,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/presets/{preset_name}/avatar")
    async def get_preset_avatar(preset_name: str, request: Request) -> Response:
        try:
            avatar = await run_read_preset_avatar(
                PresetAvatarInput(name=preset_name),
                store=deps.runtime.store,
                assets=assets_store,
                locks=deps.runtime.locks,
            )
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Preset avatar not found") from None
        except Exception as error:
            _raise_preset_error(error)
        # Source: content-addressed ETag; the URL carries ?v=revision, so immutable.
        etag = f'"{avatar.sha256}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(
            content=avatar.data,
            media_type="image/webp",
            headers={"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable"},
        )

    @app.get("/experiences")
    async def list_experiences() -> dict[str, JsonValue]:
        return {"experiences": [], "active_experience_id": None}

    @app.get("/plugins/catalog")
    async def list_plugin_catalog() -> dict[str, JsonValue]:
        return {"plugins": [], "hub_available": False}
