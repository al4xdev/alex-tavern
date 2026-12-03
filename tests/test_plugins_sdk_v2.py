"""Plugins SDK v2 tests: manifest, ordering, crash policies, and HTTP turn integration."""

import asyncio
import json
from _thread import RLock
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

import httpx
import pytest
from session_state_fakes import case as session_case
from test_llm_exchange_connections import Bytes

from backend_frontend.http.app import create_app
from backend_frontend.http.contracts import AppDependencies
from backend_logic.llm.evidence.contracts import SanitizedRecord
from backend_logic.llm.evidence.journal.event.observer import JournalEvents
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.journal.contracts import ReadInput
from backend_logic.plugins.journal.run import run as read_journal
from backend_logic.plugins.manifest.contracts import Input as ManifestInput
from backend_logic.plugins.manifest.contracts import ManifestError, PluginManifest, SemVer
from backend_logic.plugins.manifest.run import run as admit_manifest
from backend_logic.plugins.ordering.contracts import (
    CyclicDependencyError,
    MissingDependencyError,
    VersionConstraintError,
)
from backend_logic.plugins.ordering.contracts import Input as OrderingInput
from backend_logic.plugins.ordering.run import run as order_plugins
from backend_logic.plugins.runtime.contracts import Input as RuntimeInput
from backend_logic.plugins.runtime.contracts import InstalledPlugin, PluginSDK
from backend_logic.plugins.runtime.pipeline import PluginHost
from backend_logic.plugins.runtime.run import run as build_plugin_host
from backend_logic.presentation.contracts import OutputContext, OutputTexts
from backend_logic.roles.character.act.contracts import CharacterOutput
from backend_logic.roles.director.beat.contracts import DirectorBeatProposal, PhysicalProposal
from backend_logic.runtime.application.contracts import ConfigurationBinding, RuntimeState
from backend_logic.runtime.config.active.run import run as select_active
from backend_logic.runtime.config.decode.run import run as decode_config
from backend_logic.runtime.config.defaults.run import run as defaults
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.turn.execute.contracts import TurnSinks
from backend_logic.sessions.turn.input.contracts import InputContext, InputTexts, Routing
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId

_VALID_SHA256 = "a" * 64


def _manifest_doc(**overrides: JsonValue) -> dict[str, JsonValue]:
    base: dict[str, JsonValue] = {
        "plugin_id": "sample_plugin",
        "name": "Sample Plugin",
        "version": "1.2.3",
        "api_version": 2,
        "sha256": _VALID_SHA256,
        "entrypoint": "sample_plugin:setup",
        "dependencies": {},
        "permissions": ["state:read", "hooks:turn"],
        "hooks": ["narrator.context", "turn.after_commit"],
        "providers": ["custom-llm"],
    }
    base.update(overrides)
    return base


def _make_manifest(
    plugin_id: str,
    version: tuple[int, int, int] = (1, 0, 0),
    *,
    dependencies: dict[str, str] | None = None,
) -> PluginManifest:
    major, minor, patch = version
    return PluginManifest(
        plugin_id=PluginId(plugin_id),
        name=plugin_id,
        version=SemVer(major=major, minor=minor, patch=patch),
        api_version=2,
        sha256=_VALID_SHA256,
        entrypoint=f"{plugin_id}:setup",
        dependencies={PluginId(k): v for k, v in (dependencies or {}).items()},
        permissions=("hooks:turn",),
        hooks=("narrator.context",),
        providers=(),
    )


def _make_host(tmp_path: Path, *plugins: InstalledPlugin) -> tuple[PluginHost, FileStore]:
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    store = FileStore(data_root)
    host = build_plugin_host(
        RuntimeInput(
            store=store,
            locks=LockRegistry(),
            clock=lambda: "2026-01-01T00:00:00+00:00",
            plugins=plugins,
        )
    )
    return host, store


class _NoopDebugLog:
    async def append(self, session_id: SessionId, record: SanitizedRecord) -> None:
        return None


def _json_reply(payload: JsonValue) -> httpx.Response:
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _schema_name(req: httpx.Request) -> str:
    body = cast(dict[str, object], json.loads(req.content.decode()))
    fmt = cast(dict[str, object], body.get("response_format", {}))
    js = cast(dict[str, object], fmt.get("json_schema", {}))
    return str(js.get("name", ""))


def _perspective_reply(req: httpx.Request) -> httpx.Response:
    body = cast(dict[str, object], json.loads(req.content.decode()))
    fmt = cast(dict[str, object], body.get("response_format", {}))
    js = cast(dict[str, object], fmt.get("json_schema", {}))
    schema = cast(dict[str, object], js.get("schema", {}))
    props = cast(dict[str, object], schema.get("properties", {}))
    people = cast(dict[str, object], props.get("people", {}))
    items = cast(dict[str, object], people.get("items", {}))
    item_props = cast(dict[str, object], items.get("properties", {}))
    actor_ref = cast(dict[str, object], item_props.get("actor_ref", {}))
    refs = cast(list[str], actor_ref.get("enum", []))
    return _json_reply(
        {"people": [{"actor_ref": ref, "known_name": ref, "reference": ref} for ref in refs]}
    )


def _runtime_for(tmp_path: Path, client: httpx.AsyncClient, plugins: PluginHost) -> RuntimeState:
    data_root = tmp_path / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    store = FileStore(data_root)
    registry = Registry((Llama(), DeepSeek()))
    specifications = registry.specifications()
    stored = decode_config(defaults(specifications), registry=specifications)
    return RuntimeState(
        RuntimePaths(data_root, data_root),
        store,
        LockRegistry(),
        RLock(),
        ConfigurationBinding(stored, select_active(stored), registry),
        client,
        plugins,
        _NoopDebugLog(),
    )


def _start_payload() -> dict[str, JsonValue]:
    return {
        "characters": {
            "C1": {
                "mind": {
                    "name": "Ana",
                    "personality": "observant",
                    "knowledge": ["tavern"],
                    "current_mood": "calm",
                },
                "body": {"name": "Ana"},
            },
            "C2": {
                "mind": {
                    "name": "Bruno",
                    "personality": "guarded",
                    "knowledge": ["secret"],
                    "current_mood": "alert",
                },
                "body": {"name": "Bruno"},
            },
        },
        "scene": {
            "location": "Taverna do Porto",
            "time_of_day": "evening",
            "present_characters": ["C1", "C2", "Player"],
            "physical_facts": {"lighting": "candlelight"},
        },
        "controlled_character_id": "C1",
        "narrator_directives": "Keep scenes grounded.",
    }


def _narrator_payload() -> JsonValue:
    return {
        "scene_blocking": {
            "character_zones": {"Ana": "hearth", "Bruno": "doorway"},
            "action_location": "tavern main hall",
            "spatial_constraints": ["wooden counter"],
            "destination_reachable_this_beat": True,
        },
        "next_speakers": ["Bruno"],
        "perception_events": [
            {
                "event_kind": "observation",
                "subject_id": "Ana",
                "content": "Ana cumprimenta Bruno junto ao balcao.",
                "witness_ids": ["Ana", "Bruno"],
            }
        ],
        "scene_update": None,
        "mood_updates": {"Bruno": "suspicious"},
        "physical_proposal": {
            "base_revision": 0,
            "base_front_revision": 0,
            "owner_front": None,
            "consulted_refs": [],
            "reads": [],
            "registrations": [],
            "transitions": [],
            "body_updates": [],
        },
        "zone_moves": None,
        "zone_link_updates": None,
        "decision_requests": [],
        "decision_responses": [],
        "time_skip_ticks": 0,
        "time_skip_summary": "",
        "manifested_event_index": None,
    }


def test_manifest_v2_strict_admission() -> None:
    manifest = admit_manifest(
        ManifestInput(
            document=_manifest_doc(
                dependencies={"core_base": ">=1.0.0,<2.0.0"},
                permissions=["state:read", "state:write", "hooks:turn"],
                hooks=["engine.input", "narrator.context", "turn.after_commit"],
                providers=["custom-llm"],
            )
        )
    )
    assert manifest.plugin_id == PluginId("sample_plugin")
    assert manifest.api_version == 2
    assert manifest.sha256 == _VALID_SHA256
    assert manifest.version == SemVer(1, 2, 3)
    assert manifest.dependencies == {PluginId("core_base"): ">=1.0.0,<2.0.0"}
    assert manifest.permissions == ("state:read", "state:write", "hooks:turn")
    assert manifest.hooks == ("engine.input", "narrator.context", "turn.after_commit")
    assert manifest.providers == ("custom-llm",)

    invalid_cases: list[tuple[dict[str, JsonValue], str]] = [
        (_manifest_doc(api_version=1), "unsupported_api_version"),
        (_manifest_doc(api_version=True), "unsupported_api_version"),
        (_manifest_doc(unknown_field="extra"), "unknown_field"),
        (_manifest_doc(sha256="not-a-sha256"), "invalid_sha256"),
        (_manifest_doc(sha256="A" * 64), "invalid_sha256"),
        (_manifest_doc(plugin_id="Bad_Plugin"), "invalid_plugin_id"),
        (_manifest_doc(permissions=["admin:root"]), "invalid_permissions"),
        (_manifest_doc(hooks=["unknown.hook"]), "invalid_hooks"),
        (_manifest_doc(version="1.2"), "invalid_version"),
        (_manifest_doc(version="01.2.3"), "invalid_version"),
    ]
    for doc, expected_code in invalid_cases:
        with pytest.raises(ManifestError) as exc_info:
            admit_manifest(ManifestInput(document=doc))
        assert exc_info.value.code == expected_code


def test_ordering_dag_semver_and_experience_order() -> None:
    plugin_a = _make_manifest("plugin_a", (1, 5, 0))
    plugin_b = _make_manifest("plugin_b", (1, 2, 3), dependencies={"plugin_a": ">=1.0.0,<2.0.0"})
    plugin_c = _make_manifest("plugin_c", (1, 0, 0), dependencies={"plugin_b": "^1.2.0"})

    ordered = order_plugins(OrderingInput(manifests=(plugin_c, plugin_b, plugin_a))).ordered
    assert [m.plugin_id for m in ordered] == [
        PluginId("plugin_a"),
        PluginId("plugin_b"),
        PluginId("plugin_c"),
    ]

    indep_x = _make_manifest("indep_x")
    indep_y = _make_manifest("indep_y")
    ordered_with_experience = order_plugins(
        OrderingInput(
            manifests=(plugin_c, indep_y, plugin_b, indep_x, plugin_a),
            experience_order=(
                PluginId("plugin_c"),
                PluginId("indep_y"),
                PluginId("plugin_b"),
                PluginId("indep_x"),
                PluginId("plugin_a"),
            ),
        )
    ).ordered
    ids = [m.plugin_id for m in ordered_with_experience]
    assert ids.index(PluginId("plugin_a")) < ids.index(PluginId("plugin_b"))
    assert ids.index(PluginId("plugin_b")) < ids.index(PluginId("plugin_c"))
    assert ids.index(PluginId("indep_y")) < ids.index(PluginId("indep_x"))

    cyc_a = _make_manifest("cyc_a", dependencies={"cyc_b": ">=1.0.0"})
    cyc_b = _make_manifest("cyc_b", dependencies={"cyc_a": ">=1.0.0"})
    with pytest.raises(CyclicDependencyError):
        order_plugins(OrderingInput(manifests=(cyc_a, cyc_b)))

    needs_missing = _make_manifest("needs_missing", dependencies={"absent": ">=1.0.0"})
    with pytest.raises(MissingDependencyError):
        order_plugins(OrderingInput(manifests=(needs_missing,)))

    incompatible_a = _make_manifest("plugin_a", (2, 0, 0))
    with pytest.raises(VersionConstraintError):
        order_plugins(OrderingInput(manifests=(incompatible_a, plugin_b)))


async def test_hook_crash_policies_and_journal(tmp_path: Path) -> None:
    state = session_case("s-crash", 0, "note").state

    # 1. Pre-commit hooks: turn.before_commit, character.output, narrator.call
    def setup_pre_commit(sdk: PluginSDK) -> None:
        async def fail_before_commit(s: SessionState) -> SessionState:
            del s
            raise RuntimeError("before_commit boom")

        async def fail_char_output(
            out: CharacterOutput, s: SessionState, actor: ActorId, turn: int
        ) -> CharacterOutput:
            del out, s, actor, turn
            raise RuntimeError("char_output boom")

        async def fail_narrator_call(
            nxt: Callable[[], Awaitable[DirectorBeatProposal]], s: SessionState, turn: int
        ) -> DirectorBeatProposal:
            del nxt, s, turn
            raise RuntimeError("narrator_call boom")

        if sdk.plugin_id == PluginId("pre_before"):
            sdk.hooks.on_turn_before_commit(sdk.plugin_id, fail_before_commit)
        elif sdk.plugin_id == PluginId("pre_char"):
            sdk.hooks.on_character_output(sdk.plugin_id, fail_char_output)
        elif sdk.plugin_id == PluginId("pre_narrator"):
            sdk.hooks.on_narrator_call(sdk.plugin_id, fail_narrator_call)

    host, store = _make_host(
        tmp_path,
        InstalledPlugin(manifest=_make_manifest("pre_before"), setup=setup_pre_commit),
        InstalledPlugin(manifest=_make_manifest("pre_char"), setup=setup_pre_commit),
        InstalledPlugin(manifest=_make_manifest("pre_narrator"), setup=setup_pre_commit),
    )
    host.boot(Registry(()))

    with pytest.raises(RuntimeError, match="before_commit boom"):
        await host.hooks.run_turn_before_commit(state)
    assert PluginId("pre_before") in host.disabled_for_boot
    assert await host.hooks.run_turn_before_commit(state) is state

    with pytest.raises(RuntimeError, match="char_output boom"):
        await host.hooks.run_character_output(
            CharacterOutput("hi", None, None), state, ActorId("C1"), 1
        )
    assert PluginId("pre_char") in host.disabled_for_boot

    async def inner_proposal() -> DirectorBeatProposal:
        return DirectorBeatProposal(
            next_speakers=[],
            perception_events=[],
            scene_update=None,
            mood_updates=None,
            physical_proposal=PhysicalProposal(0, 0, None, [], [], [], [], []),
            zone_moves={},
            zone_link_updates={},
            decision_requests=[],
            decision_responses=[],
            time_skip_ticks=0,
            time_skip_summary="",
            manifested_event_index=None,
            blocking={},
            extensions={},
        )

    with pytest.raises(RuntimeError, match="narrator_call boom"):
        await host.hooks.run_narrator_call(inner_proposal, state, 1)
    assert PluginId("pre_narrator") in host.disabled_for_boot

    for pid in ("pre_before", "pre_char", "pre_narrator"):
        kinds = [
            ev.kind for ev in read_journal(ReadInput(plugin_id=PluginId(pid)), store=store).events
        ]
        assert "crashed" in kinds
        assert "disabled_for_boot" in kinds

    # 2. Post-commit hook (turn.after_commit): disables, journals, swallows so next plugin runs
    second_ran = False

    def setup_post_failing(sdk: PluginSDK) -> None:
        async def fail_after(s: SessionState) -> None:
            del s
            raise RuntimeError("after_commit boom")

        sdk.hooks.on_turn_after_commit(sdk.plugin_id, fail_after)

    def setup_post_healthy(sdk: PluginSDK) -> None:
        async def ok_after(s: SessionState) -> None:
            del s
            nonlocal second_ran
            second_ran = True

        sdk.hooks.on_turn_after_commit(sdk.plugin_id, ok_after)

    host2, store2 = _make_host(
        tmp_path / "post",
        InstalledPlugin(manifest=_make_manifest("post_fail"), setup=setup_post_failing),
        InstalledPlugin(manifest=_make_manifest("post_ok"), setup=setup_post_healthy),
    )
    host2.boot(Registry(()))

    await host2.hooks.run_turn_after_commit(state)
    assert second_ran is True
    assert PluginId("post_fail") in host2.disabled_for_boot
    assert PluginId("post_ok") not in host2.disabled_for_boot
    post_kinds = [
        ev.kind
        for ev in read_journal(ReadInput(plugin_id=PluginId("post_fail")), store=store2).events
    ]
    assert "crashed" in post_kinds

    # 3. engine.input and engine.output: re-raise WITHOUT disabling filter
    input_calls = 0
    output_calls = 0

    def setup_filters(sdk: PluginSDK) -> None:
        async def fail_input(texts: InputTexts, ctx: InputContext) -> InputTexts:
            del texts, ctx
            nonlocal input_calls
            input_calls += 1
            raise RuntimeError("input filter boom")

        async def fail_output(texts: OutputTexts, ctx: OutputContext) -> OutputTexts:
            del texts, ctx
            nonlocal output_calls
            output_calls += 1
            raise RuntimeError("output filter boom")

        sdk.hooks.on_engine_input(sdk.plugin_id, fail_input)
        sdk.hooks.on_engine_output(sdk.plugin_id, fail_output)

    host3, store3 = _make_host(
        tmp_path / "filters",
        InstalledPlugin(manifest=_make_manifest("filter_plugin"), setup=setup_filters),
    )
    host3.boot(Registry(()))

    in_texts = InputTexts(speech="ola", thought="", action="", event="")
    in_ctx = InputContext(
        state=state,
        turn_number=1,
        operation_id="op-1",
        routing=Routing(requested_force_speaker=None, skip=False, audience=None),
    )
    out_texts = OutputTexts(operation="turn", viewer_id=ActorId("C1"), texts={"narration": "hi"})
    out_ctx = OutputContext(state=state, turn_number=1, operation_id="op-1")

    for _ in range(2):
        with pytest.raises(RuntimeError, match="input filter boom"):
            await host3.hooks.run_engine_input(in_texts, in_ctx)
        with pytest.raises(RuntimeError, match="output filter boom"):
            await host3.hooks.run_engine_output(out_texts, out_ctx)

    assert input_calls == 2
    assert output_calls == 2
    assert PluginId("filter_plugin") not in host3.disabled_for_boot
    filter_kinds = [
        ev.kind
        for ev in read_journal(ReadInput(plugin_id=PluginId("filter_plugin")), store=store3).events
    ]
    assert filter_kinds.count("input_filter_failed") == 2
    assert filter_kinds.count("output_filter_failed") == 2

    # 4. asyncio.CancelledError propagates directly without disabling the plugin
    def setup_cancel(sdk: PluginSDK) -> None:
        async def cancel_before(s: SessionState) -> SessionState:
            del s
            raise asyncio.CancelledError()

        sdk.hooks.on_turn_before_commit(sdk.plugin_id, cancel_before)

    host4, store4 = _make_host(
        tmp_path / "cancel",
        InstalledPlugin(manifest=_make_manifest("cancel_plugin"), setup=setup_cancel),
    )
    host4.boot(Registry(()))

    with pytest.raises(asyncio.CancelledError):
        await host4.hooks.run_turn_before_commit(state)
    assert PluginId("cancel_plugin") not in host4.disabled_for_boot
    cancel_kinds = [
        ev.kind
        for ev in read_journal(ReadInput(plugin_id=PluginId("cancel_plugin")), store=store4).events
    ]
    assert cancel_kinds == ["loaded"]


async def test_plugin_host_lifecycle_and_http_turn_integration(tmp_path: Path) -> None:
    extra_director_line = "PLUGIN_DIRECTOR_CONTEXT_LINE"
    after_commit_revisions: list[int] = []
    teardown_called = False
    director_prompts: list[str] = []

    def setup_broken(sdk: PluginSDK) -> None:
        async def orphan_context(
            lines: list[str], state: SessionState, turn_number: int
        ) -> list[str]:
            del state, turn_number
            return [*lines, "SHOULD_BE_REMOVED"]

        sdk.hooks.on_narrator_context(sdk.plugin_id, orphan_context)
        raise RuntimeError("broken setup")

    def setup_healthy(sdk: PluginSDK) -> None:
        async def add_context(lines: list[str], state: SessionState, turn_number: int) -> list[str]:
            del state, turn_number
            return [*lines, extra_director_line]

        async def transform_char(
            output: CharacterOutput,
            state: SessionState,
            character_id: ActorId,
            turn_number: int,
        ) -> CharacterOutput:
            del state, turn_number
            if character_id == ActorId("C2") and output.speech is not None:
                return CharacterOutput(
                    speech=f"{output.speech} [char-hook]",
                    thought=output.thought,
                    action_intent=output.action_intent,
                )
            return output

        async def observe_commit(state: SessionState) -> None:
            after_commit_revisions.append(state.revision)

        async def transform_output(texts: OutputTexts, context: OutputContext) -> OutputTexts:
            del context
            updated = dict(texts.texts)
            if "narration" in updated and updated["narration"].strip():
                updated["narration"] = f"{updated['narration']} [output-hook]"
            return OutputTexts(
                operation=texts.operation,
                viewer_id=texts.viewer_id,
                texts=updated,
            )

        sdk.hooks.on_narrator_context(sdk.plugin_id, add_context)
        sdk.hooks.on_character_output(sdk.plugin_id, transform_char)
        sdk.hooks.on_turn_after_commit(sdk.plugin_id, observe_commit)
        sdk.hooks.on_engine_output(sdk.plugin_id, transform_output)

    async def teardown_healthy() -> None:
        nonlocal teardown_called
        teardown_called = True

    host, store = _make_host(
        tmp_path,
        InstalledPlugin(manifest=_make_manifest("broken_plugin"), setup=setup_broken),
        InstalledPlugin(
            manifest=_make_manifest("healthy_plugin"),
            setup=setup_healthy,
            teardown=teardown_healthy,
        ),
    )
    host.boot(Registry(()))
    await host.cleanup_failed_setups()

    assert host.failed == [PluginId("broken_plugin")]
    assert host.loaded == [PluginId("healthy_plugin")]
    broken_kinds = [
        ev.kind
        for ev in read_journal(ReadInput(plugin_id=PluginId("broken_plugin")), store=store).events
    ]
    assert "setup_failed" in broken_kinds

    def handle_model(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        if schema == "perspective_identity":
            return _perspective_reply(req)
        if schema == "narrator_turn":
            director_prompts.append(req.content.decode("utf-8"))
            return _json_reply(_narrator_payload())
        if schema == "prose_narration":
            return _json_reply({"narration": "Ana acena para Bruno na taverna."})
        if schema == "character_response":
            return _json_reply(
                {
                    "speech": "Boa noite, Ana.",
                    "thought": "PRIVATE-THOUGHT",
                    "action_intent": None,
                }
            )
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})

    op_counter = 0
    sess_counter = 0

    def new_op() -> str:
        nonlocal op_counter
        op_counter += 1
        return f"op-{op_counter}"

    def new_sess() -> str:
        nonlocal sess_counter
        sess_counter += 1
        return f"sess-{sess_counter}"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_model)) as model_client:
        runtime = _runtime_for(tmp_path, model_client, host)
        host.bind_host(runtime)
        app = create_app(
            AppDependencies(
                runtime=runtime,
                events=JournalEvents(
                    store=runtime.store,
                    locks=runtime.locks,
                    recorded_at=lambda: "2026-01-01T00:00:00+00:00",
                ),
                turn_sinks=TurnSinks(),
                clock=lambda: "2026-01-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
                turn_hooks=host.build_turn_hooks(),
                version="2.0.0-test",
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as api:
            started = await api.post("/session/start", json=_start_payload())
            assert started.status_code == 200
            sid = started.json()["session_id"]

            turn = await api.post(
                f"/session/{sid}/turn",
                json={"speech": "Boa noite, Bruno.", "thought": "Observando."},
            )
            assert turn.status_code == 200
            turn_data = turn.json()

            assert len(director_prompts) == 1
            assert extra_director_line in director_prompts[0]
            assert "SHOULD_BE_REMOVED" not in director_prompts[0]

            assert len(turn_data["character_responses"]) == 1
            assert turn_data["character_responses"][0]["character_id"] == "C2"
            assert turn_data["character_responses"][0]["speech"] == "Boa noite, Ana. [char-hook]"

            assert after_commit_revisions == [1]
            assert turn_data["narration"].endswith("[output-hook]")

    await host.shutdown()
    assert teardown_called is True
    healthy_kinds = [
        ev.kind
        for ev in read_journal(ReadInput(plugin_id=PluginId("healthy_plugin")), store=store).events
    ]
    assert "unloaded" in healthy_kinds
