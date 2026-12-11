"""Director beat tests (`roles/director/beat` + `sessions/turn/beat`; S28a 1..6)."""

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Literal

import httpx
import pytest
from test_compaction_restore import Harness
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.conversation.confidentiality.contracts import REDACTION_MARKER
from backend_logic.llm.call.contracts import CallError
from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.roles.director.beat import run as director_beat
from backend_logic.roles.director.beat.context import run as director_context
from backend_logic.roles.director.beat.context.contracts import Input as ContextInput
from backend_logic.roles.director.beat.contracts import (
    HINT_CORRECTION,
    DirectorBeatProposal,
    ModelCall,
)
from backend_logic.roles.director.beat.contracts import Input as DirectorInput
from backend_logic.roles.director.beat.decode import run as director_decode
from backend_logic.roles.director.beat.decode.contracts import Input as DecodeInput
from backend_logic.roles.director.beat.schema import run as director_schema
from backend_logic.roles.director.beat.schema.contracts import Input as SchemaInput
from backend_logic.roles.director.physical.capture import run as capturing_physical
from backend_logic.roles.director.physical.capture.contracts import Input as PhysicalCaptureInput
from backend_logic.roles.director.planning.decisions.capture import run as capturing_decisions
from backend_logic.roles.director.planning.decisions.capture.contracts import (
    Input as DecisionCaptureInput,
)
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as model
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import (
    HistoryRecord,
    InputHistory,
    InputRecord,
    UndoSnapshot,
)
from backend_logic.sessions.turn.beat import run as running_beat
from backend_logic.sessions.turn.beat.contracts import Input as BeatRunInput
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.fronts.contracts import FrontState, PendingDecision
from backend_logic.world.physical.contracts import DurableState, PassageEntity, PhysicalValue
from backend_logic.world.scene.contracts import Scene


def _make_state(
    run: Harness, *, with_secrets: bool = False, isolated_zones: bool = False
) -> SessionState:
    state = run.seed()
    state.characters = {
        ActorId("C1"): Character(
            Mind("Ana", "observant", [], "calm"), Body("Ana", "tall", "wool cloak")
        ),
        ActorId("C2"): Character(
            Mind("Bruno", "cautious", [], "alert"), Body("Bruno", "stocky", "leather vest")
        ),
        ActorId("C3"): Character(
            Mind("Caio", "cheerful", [], "relaxed"), Body("Caio", "lean", "linen shirt")
        ),
    }
    state.scene = Scene(
        location="A wooden tavern.",
        time_of_day="evening",
        present_characters=[ActorId("C1"), ActorId("C2"), "Player"],
        physical_facts={"lighting": "candlelight"},
        zones={"hearth": [], "cellar": []} if isolated_zones else {},
        positions={ActorId("C1"): "hearth", ActorId("C2"): "cellar"} if isolated_zones else {},
    )
    state.durable_state = DurableState(
        {
            "tavern-door": PassageEntity(
                "tavern-door",
                "tavern.door",
                "A wooden tavern.",
                0,
                "scenario-bootstrap:tavern-door",
                {"aperture": PhysicalValue("closed", 0, "scenario-bootstrap:tavern-door", None)},
            )
        }
    )
    state.front_state = FrontState(
        revision=0,
        fronts=[],
        events=[],
        decisions=[
            PendingDecision(
                "dec-1",
                None,
                ActorId("C2"),
                "Does Bruno open the tavern door?",
                [],
                "pending",
                None,
                "",
            )
        ],
        scheduler_cursor=None,
    )
    state.revision = 0
    snap = UndoSnapshot(
        deepcopy(state.scene),
        0,
        {cid: deepcopy(c.body) for cid, c in state.characters.items()},
        {cid: c.mind.current_mood for cid, c in state.characters.items()},
        {},
        deepcopy(state.dispositions),
        0,
        None,
        deepcopy(state.durable_state),
        deepcopy(state.front_state),
        [],
        deepcopy(state.watcher),
    )
    if with_secrets:
        records = [
            HistoryRecord(
                ActorId("C1"),
                "Remember the code OBSIDIAN77.",
                "thought",
                False,
                None,
                "zone",
            ),
            HistoryRecord(
                ActorId("C2"),
                "The vault key is SAPPHIRE88.",
                "speech",
                False,
                [ActorId("C1")],
                "whisper",
            ),
        ]
    else:
        records = [
            HistoryRecord(
                ActorId("C1"), "Ana steps into the tavern.", "action", False, None, "zone"
            )
        ]
    state.history = InputHistory(compacted_through=0, inputs=[InputRecord(1, snap, None, records)])
    return state


def _public_payload(
    *,
    character_zones: dict[str, JsonValue] | None = None,
    next_speakers: list[JsonValue] | None = None,
    perception_events: list[JsonValue] | None = None,
    scene_update: dict[str, JsonValue] | None = None,
    mood_updates: dict[str, JsonValue] | None = None,
    zone_moves: dict[str, JsonValue] | None = None,
    manifested_event_index: int | None = None,
    extra: dict[str, JsonValue] | None = None,
) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = {
        "scene_blocking": {
            "character_zones": (
                {"Ana": "hearth", "Bruno": "doorway"}
                if character_zones is None
                else character_zones
            ),
            "action_location": "tavern main hall",
            "spatial_constraints": ["wooden counter"],
            "destination_reachable_this_beat": True,
        },
        "next_speakers": ["Ana"] if next_speakers is None else next_speakers,
        "perception_events": (
            [
                {
                    "event_kind": "observation",
                    "subject_id": "Ana",
                    "content": "Ana looks around the quiet room.",
                    "witness_ids": ["Bruno"],
                }
            ]
            if perception_events is None
            else perception_events
        ),
        "scene_update": scene_update,
        "mood_updates": mood_updates,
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
        "zone_moves": zone_moves,
        "zone_link_updates": None,
        "decision_requests": [],
        "decision_responses": [],
        "time_skip_ticks": 0,
        "time_skip_summary": "",
        "manifested_event_index": manifested_event_index,
    }
    if extra:
        payload.update(extra)
    return payload


def _caller(runtime: RuntimeState) -> ModelCall:
    binding = capture(runtime)

    async def sleep(_delay: float) -> None:
        return None

    async def call(request: ModelInput) -> CallOutput:
        return await model(request, binding=binding, sleep=sleep)

    return call


def _rt_store(tmp_path: Path) -> Store:
    root = tmp_path / "rt"
    root.mkdir(exist_ok=True)
    return Store(root)


def _beat_input(
    state: SessionState,
    *,
    forced: ActorId | Literal["Narrator"] | None = None,
    hint: str = "",
    hint_is_control: bool = False,
) -> BeatRunInput:
    physical = capturing_physical.run(
        PhysicalCaptureInput(
            state.revision,
            state.characters,
            state.scene,
            state.front_state,
            state.durable_state,
            None,
        )
    )
    decisions = capturing_decisions.run(
        DecisionCaptureInput(
            state.revision,
            state.characters,
            state.scene,
            state.front_state,
            state.durable_state,
            None,
        )
    )
    return BeatRunInput(
        state=state,
        step=2,
        forced_speaker=forced,
        hint=hint,
        hint_is_control=hint_is_control,
        front_id=None,
        selected_event_ids=(),
        physical_context=physical,
        decision_context=decisions,
        output_tokens=TokenCount(2048),
    )


async def test_basic_director_beat_schema_decoding_and_dashes(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    snapshot = deepcopy(state)
    received: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        received.append(req)
        payload = _public_payload(
            character_zones={
                "Ana": "near the bar \u2014 watching",
                "Bruno": "by the door \u2013 tense",
            },
            next_speakers=["Ana", "Bruno"],
            perception_events=[
                {
                    "event_kind": "observation",
                    "subject_id": "Ana",
                    "content": "Ana glances toward the door \u2014 cautious and quiet.",
                    "witness_ids": ["Ana", "Bruno"],
                }
            ],
            scene_update={"candle_lit": True, "mood_note": "tense \u2014 quiet"},
            mood_updates={"Bruno": "wary \u2013 alert"},
            zone_moves={"Ana": "hearth"},
        )
        body: JsonValue = {
            "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        result = await running_beat.run(_beat_input(state), call=_caller(runtime))

    assert state == snapshot
    assert len(received) == 1
    body = json.loads(received[0].content)
    schema = body["response_format"]["json_schema"]
    assert schema["name"] == "narrator_turn"
    assert "manifested_event_index" not in schema["schema"]["required"]
    props = schema["schema"]["properties"]
    assert props["next_speakers"]["items"]["enum"] == ["Ana", "Bruno"]
    assert props["perception_events"]["items"]["properties"]["subject_id"]["enum"] == [
        "Ana",
        "Bruno",
        "Narrator",
    ]
    assert result.next_speakers == [ActorId("C1"), ActorId("C2")]
    assert result.perception_events[0].subject == ActorId("C1")
    # S28a Case 1 confirmed Source fact: eligible_witnesses excludes subject_id
    assert result.perception_events[0].witnesses == (ActorId("C2"),)
    assert result.perception_events[0].content == "Ana glances toward the door, cautious and quiet."
    assert result.zone_moves == {ActorId("C1"): "hearth"}
    assert result.blocking == {
        ActorId("C1"): "near the bar, watching",
        ActorId("C2"): "by the door-tense",
    }
    assert result.scene_update == {"candle_lit": "true", "mood_note": "tense, quiet"}
    assert result.mood_updates == {ActorId("C2"): "wary-alert"}


async def test_forced_speaker_and_queue_schema_rejections(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    replies: list[list[JsonValue]] = [["Narrator"], ["Bruno"]]

    def handle(_req: httpx.Request) -> httpx.Response:
        speakers: list[JsonValue] = (
            replies.pop(0) if replies else ["Bruno", "Bruno", "Narrator", "Ana"]
        )
        payload = _public_payload(next_speakers=speakers)
        body: JsonValue = {
            "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        r_narr = await running_beat.run(
            _beat_input(state, forced="Narrator"), call=_caller(runtime)
        )
        assert r_narr.next_speakers == ["Narrator"]
        r_c2 = await running_beat.run(
            _beat_input(state, forced=ActorId("C2")), call=_caller(runtime)
        )
        assert r_c2.next_speakers == [ActorId("C2")]

        # Absent forced actor raises ValueError before calling model
        with pytest.raises(ValueError, match="Forced actor is not present"):
            await running_beat.run(_beat_input(state, forced=ActorId("C3")), call=_caller(runtime))

        # Unforced Narrator / >3 speakers rejected by JSON schema across 3 attempts
        with pytest.raises(CallError):
            await running_beat.run(_beat_input(state), call=_caller(runtime))


async def test_hint_pressure_retry_and_control_signal(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run)
    requests: list[dict[str, JsonValue]] = []
    mode = "retry_then_manifest"

    def handle(req: httpx.Request) -> httpx.Response:
        requests.append(json.loads(req.content))
        idx = 0 if (mode == "retry_then_manifest" and len(requests) == 2) else None
        payload = _public_payload(manifested_event_index=idx)
        body: JsonValue = {
            "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        # 4a: first reply null triggers single HINT_CORRECTION retry, second manifests 0
        res_4a = await running_beat.run(
            _beat_input(state, hint="A shutter bangs open.", hint_is_control=False),
            call=_caller(runtime),
        )
        assert len(requests) == 2 and res_4a.manifested_event_index == 0
        msgs_second = requests[1]["messages"]
        assert isinstance(msgs_second, list) and isinstance(msgs_second[-1], dict)
        assert msgs_second[-1]["content"] == HINT_CORRECTION

        # 4b: both null -> still returns None after 2 calls (matches observed S28a 4b)
        mode = "both_null"
        before = len(requests)
        res_4b = await running_beat.run(
            _beat_input(state, hint="A shutter bangs open.", hint_is_control=False),
            call=_caller(runtime),
        )
        assert len(requests) - before == 2 and res_4b.manifested_event_index is None

        # 4c: control signal -> single call, manifested_event_index not required
        before = len(requests)
        res_4c = await running_beat.run(
            _beat_input(state, hint="CLOCK_SKIP_INVITE", hint_is_control=True),
            call=_caller(runtime),
        )
        assert len(requests) - before == 1 and res_4c.manifested_event_index is None


async def test_redaction_and_isolated_zone_witness_clamping(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    state = _make_state(run, with_secrets=True, isolated_zones=True)

    def handle(_req: httpx.Request) -> httpx.Response:
        payload = _public_payload(
            character_zones={"Ana": "mutters OBSIDIAN77", "Bruno": "in cellar"},
            next_speakers=["Ana"],
            perception_events=[
                {
                    "event_kind": "observation",
                    "subject_id": "Ana",
                    "content": "Ana repeats OBSIDIAN77",
                    "witness_ids": ["Ana", "Bruno"],
                }
            ],
            scene_update={"a": "SAPPHIRE88", "b": "OBSIDIAN77"},
        )
        body: JsonValue = {
            "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        res = await running_beat.run(_beat_input(state), call=_caller(runtime))

    assert "OBSIDIAN77" not in res.perception_events[0].content
    assert REDACTION_MARKER in res.perception_events[0].content
    assert REDACTION_MARKER in res.blocking[ActorId("C1")]
    assert res.scene_update is not None
    assert REDACTION_MARKER in str(res.scene_update["b"])
    assert res.scene_update["a"] == "SAPPHIRE88"
    assert res.perception_events[0].witnesses == ()


async def test_schema_and_decoder_wrappers_carry_an_extra_field_the_core_never_sees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """docs/design/plugin-seams.md: context, schema and decode seams of `roles.director.beat`.

    The schema wrapper declares `tone`; the decode wrapper removes it from the admitted
    document and keeps it for its own plugin before calling the strict core decoder.
    """
    run = Harness(tmp_path)
    state = _make_state(run)
    received: list[httpx.Request] = []
    kept: list[JsonValue] = []
    core_context = director_context.run
    core_schema = director_schema.run
    core_decode = director_decode.run

    def handle(req: httpx.Request) -> httpx.Response:
        received.append(req)
        payload = _public_payload(extra={"tone": "tense"})
        body: JsonValue = {
            "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    def context(initial: ContextInput) -> tuple[str, ...]:
        assert "Ana" in {item.mind.name for item in initial.characters.values()}
        return ("PLUGIN-LINE-1", *core_context(initial))

    def schema(initial: SchemaInput) -> dict[str, JsonValue]:
        document = core_schema(initial)
        properties, required = document["properties"], document["required"]
        assert isinstance(properties, dict) and isinstance(required, list)
        properties["tone"] = {"type": "string"}
        required.append("tone")
        return document

    def decode(initial: DecodeInput) -> DirectorBeatProposal:
        document = dict(initial.document)
        kept.append(document.pop("tone"))
        return core_decode(replace(initial, document=document))

    monkeypatch.setattr(director_context, "run", context)
    monkeypatch.setattr(director_schema, "run", schema)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        # Schema wrapper alone: the strict core decoder refuses the undeclared field.
        with pytest.raises(ValueError, match="fields the core schema does not declare"):
            await running_beat.run(_beat_input(state), call=_caller(runtime))
        monkeypatch.setattr(director_decode, "run", decode)
        result = await running_beat.run(_beat_input(state), call=_caller(runtime))
    assert kept == ["tense"]
    assert result.next_speakers == [ActorId("C1")]
    assert not hasattr(result, "extensions")
    wire_body = json.loads(received[-1].content)
    assert "PLUGIN CONTEXT:\n  PLUGIN-LINE-1" in wire_body["messages"][1]["content"]
    wire_schema = wire_body["response_format"]["json_schema"]["schema"]
    assert wire_schema["properties"]["tone"] == {"type": "string"}
    assert "tone" in wire_schema["required"]


@pytest.mark.parametrize("speaker", ["C2", "C9"])
async def test_turn_beat_revalidates_a_wrapped_director_proposal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, speaker: str
) -> None:
    """A wrapper of `roles.director.beat.run` (former narrator.call/output) is re-admitted."""
    run = Harness(tmp_path)
    state = _make_state(run)
    received: list[httpx.Request] = []
    core_beat = director_beat.run

    def handle(req: httpx.Request) -> httpx.Response:
        received.append(req)
        body: JsonValue = {"choices": [{"message": {"content": json.dumps(_public_payload())}}]}
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async def wrapped(initial: DirectorInput, *, call: ModelCall) -> DirectorBeatProposal:
        proposal = await core_beat(initial, call=call)
        return replace(proposal, next_speakers=[ActorId(speaker)])

    monkeypatch.setattr(director_beat, "run", wrapped)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        if speaker == "C9":
            with pytest.raises(ValueError, match="Invalid canonical Director actor reference"):
                await running_beat.run(_beat_input(state), call=_caller(runtime))
        else:
            result = await running_beat.run(_beat_input(state), call=_caller(runtime))
            assert result.next_speakers == [ActorId("C2")]
    assert len(received) == 1
