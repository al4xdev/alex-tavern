"""Committed-turn presentation retry and the engine boundary wire, over HTTP.

Oracle: Source runner.py 1507 (`_present_output(game, "turn", result, retain=True)`),
3041-3124 (retention before the output filter, `retry_presentation`), main.py 194-219
(503 `engine_transform_failed`, 409 `presentation_unavailable`) and 881-887 (retry
route), plus the unchanged frontend (api.js apiFetch, composer.js retryTurn), which
retries only `phase == "output" && committed` and only through the retry route.

A Plugins 2 wrapper at a seam is simulated by replacing the seam module's `run`
attribute (monkeypatch restores it after each test). The model is a scripted
`httpx.MockTransport`; every model call is recorded.
"""

import asyncio
import json
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx
import pytest
from test_http_adapter import (
    _deps,
    _id_counters,
    _json_reply,
    _narrator_payload,
    _perspective_reply,
    _runtime_for,
    _schema_name,
    _start_payload,
)

from backend_frontend.http.app import create_app
from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.prepare.contracts import Compacted, Report
from backend_logic.sessions.presentation.contracts import (
    MoveSuggestion,
    SuggestionsPayload,
    decode_payload,
    encode_payload,
)
from backend_logic.sessions.presentation.present.suggestions import run as suggestions_seam
from backend_logic.sessions.publish import run as publish_seam
from backend_logic.sessions.publish.contracts import Announce, Write
from backend_logic.sessions.publish.contracts import Input as PublishInput
from backend_logic.sessions.publish.contracts import Output as PublishOutput
from backend_logic.sessions.reader.contracts import ReaderState
from backend_logic.sessions.reader.present import run as state_seam
from backend_logic.sessions.turn.execute.contracts import (
    AutomaticCompactionSummary,
    EffectiveInputView,
    ReaderCharacterResponse,
    TurnBeat,
    TurnResult,
)
from backend_logic.sessions.turn.input.contracts import InputTexts
from backend_logic.sessions.turn.input.transform import run as input_seam
from backend_logic.sessions.turn.present.output import run as turn_output_seam
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.wire import WireError
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.resolution.contracts import StopReason

SECRET = "SECRET-THOUGHT-BRUNO-PRIVATE"
CLOCK = "2026-01-01T00:00:00+00:00"
OUTPUT_DETAIL = "The required output transformation failed. Try again."
SUPERSEDED = {
    "error": "presentation_unavailable",
    "detail": "Presentation superseded; reload the session",
}
# Distinct per call: the character role refuses repeated speech.
REPLIES = (
    "Boa noite, Ana. O que a traz aqui?",
    "A chuva nao deve parar antes da meia-noite.",
    "Ouvi dizer que o navio do norte atrasou.",
    "Prefiro conversar longe da porta.",
)


def _pinned(req: httpx.Request, token: str) -> int:
    """The Director schema pins each base revision to a single-value enum."""
    body = json.loads(req.content.decode())
    props = body["response_format"]["json_schema"]["schema"]["properties"]
    enum = props["physical_proposal"]["properties"][token].get("enum")
    return int(enum[0]) if enum else 0


@dataclass
class Model:
    """Scripted provider. `gate` holds the Director call open to observe the lock."""

    timeline: list[str]
    calls: list[str] = field(default_factory=list)
    gate: asyncio.Event | None = None
    entered: asyncio.Event = field(default_factory=asyncio.Event)

    async def handle(self, req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        self.calls.append(schema)
        self.timeline.append(f"model:{schema}")
        if schema == "perspective_identity":
            return _perspective_reply(req)
        if schema == "narrator_turn":
            if self.gate is not None:
                self.entered.set()
                await self.gate.wait()
            payload = _narrator_payload()
            assert isinstance(payload, dict)
            proposal = payload["physical_proposal"]
            assert isinstance(proposal, dict)
            proposal["base_revision"] = _pinned(req, "base_revision")
            proposal["base_front_revision"] = _pinned(req, "base_front_revision")
            return _json_reply(payload)
        if schema == "prose_narration":
            count = self.calls.count("prose_narration")
            return _json_reply({"narration": f"Ana acena para Bruno pela {count}a vez."})
        if schema == "character_response":
            count = self.calls.count("character_response")
            return _json_reply(
                {"speech": REPLIES[count - 1], "thought": SECRET, "action_intent": None}
            )
        if schema == "character_move_suggestions":
            return _json_reply(
                {
                    "suggestions": [
                        {"speech": "Vamos sentar.", "thought": "", "action_intent": None},
                        {"speech": "", "thought": "Observo.", "action_intent": "Olha a porta"},
                        {"speech": "Que noite.", "thought": "", "action_intent": None},
                    ]
                }
            )
        return httpx.Response(400, json={"error": f"unexpected schema: {schema}"})


class TurnSeam:
    """A stand-in wrapper at `sessions.turn.present.output` (former engine.output turn)."""

    def __init__(self, timeline: list[str]) -> None:
        self.timeline = timeline
        self.inputs: list[TurnResult] = []
        self.fail = False
        self.gate: asyncio.Event | None = None
        self.entered = asyncio.Event()

    async def run(self, initial: TurnResult) -> TurnResult:
        self.inputs.append(initial)
        self.timeline.append("seam:enter")
        if self.gate is not None:
            self.entered.set()
            await self.gate.wait()
        self.timeline.append("seam:exit")
        if self.fail:
            raise RuntimeError("presentation wrapper boom")
        return replace(
            initial,
            narration=f"{initial.narration} [presented]",
            beats=[
                replace(beat, narration=f"{beat.narration} [presented]") for beat in initial.beats
            ],
        )


class Publishes:
    """Counts every durable session write (`sessions.publish`, the single write path)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.revisions: list[int] = []
        original = publish_seam.run

        def counting(
            initial: PublishInput, *, store: FileStore, announce: Announce = _silent
        ) -> PublishOutput:
            self.revisions.append(initial.candidate.revision)
            return original(initial, store=store, announce=announce)

        monkeypatch.setattr(publish_seam, "run", counting)


def _silent(write: Write) -> None:
    return None


@dataclass
class App:
    api: httpx.AsyncClient
    model: Model
    store: FileStore
    operation_ids: list[str]


class Apps:
    """One application per data root, each with its own model client and id counters."""

    def __init__(self, tmp_path: Path, timeline: list[str]) -> None:
        self.tmp_path = tmp_path
        self.timeline = timeline
        self.clients: list[httpx.AsyncClient] = []

    async def open(self, name: str) -> App:
        model = Model(self.timeline)
        model_client = httpx.AsyncClient(transport=httpx.MockTransport(model.handle))
        runtime = _runtime_for(self.tmp_path / name, model_client)
        new_op, new_sess, generated = _id_counters()
        app = create_app(
            _deps(
                runtime,
                clock=lambda: CLOCK,
                new_operation_id=new_op,
                new_session_id=new_sess,
            )
        )
        api = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.clients += [model_client, api]
        return App(api, model, runtime.store, generated)

    async def close(self) -> None:
        for client in self.clients:
            await client.aclose()


async def _start(app: App) -> str:
    started = await app.api.post("/session/start", json=_start_payload())
    assert started.status_code == 200, started.text
    sid = started.json()["session_id"]
    assert isinstance(sid, str)
    return sid


def _turn_entry(store: FileStore, sid: str) -> dict[str, JsonValue]:
    document = store.read_json(f"sessions/{sid}/presentation.json")
    assert isinstance(document, dict) and document["schema_version"] == 1
    operations = document["operations"]
    assert isinstance(operations, dict)
    entry = operations["turn"]
    assert isinstance(entry, dict)
    return entry


def _without_error(body: JsonValue) -> JsonValue:
    assert isinstance(body, dict) and body["error"] is None
    return {key: value for key, value in body.items() if key != "error"}


async def _retry(app: App, sid: str, operation_id: str) -> httpx.Response:
    return await app.api.get(
        f"/session/{sid}/presentation/turn", params={"operation_id": operation_id}
    )


async def test_failed_turn_presentation_is_retained_and_retried_without_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    timeline: list[str] = []
    seam = TurnSeam(timeline)
    monkeypatch.setattr(turn_output_seam, "run", seam.run)
    publishes = Publishes(monkeypatch)
    apps = Apps(tmp_path, timeline)
    try:
        # Control: an identical application whose presentation succeeds the first time.
        control = await apps.open("control")
        control_sid = await _start(control)
        control_turn = await control.api.post(
            f"/session/{control_sid}/turn",
            json={"speech": "Boa noite, Bruno.", "thought": "Preciso observar."},
        )
        assert control_turn.status_code == 200, control_turn.text
        assert control_turn.json()["narration"].endswith(" [presented]")
        control_seam_input = seam.inputs[-1]

        app = await apps.open("subject")
        sid = await _start(app)
        assert sid == control_sid  # same id: same deterministic turn on both sides
        seam.inputs.clear()
        publishes.revisions.clear()
        seam.fail = True
        failed = await app.api.post(
            f"/session/{sid}/turn",
            json={"speech": "Boa noite, Bruno.", "thought": "Preciso observar."},
        )
        assert failed.status_code == 503
        operation_id = app.operation_ids[-1]
        assert failed.json() == {
            "error": "engine_transform_failed",
            "detail": OUTPUT_DETAIL,
            "phase": "output",
            "operation": "turn",
            "operation_id": operation_id,
            "committed": True,
        }
        # Committed exactly once, before the presentation ran.
        assert publishes.revisions == [1]
        state = (await app.api.get(f"/session/{sid}/state")).json()
        assert state["revision"] == 1 and state["canUndo"] is True
        own_speech = [
            row
            for row in state["history"]
            if row["speakerRoutingId"] == "C1" and row["content_type"] == "speech"
        ]
        assert len(own_speech) == 1

        # Retained: the controlled actor's projection at the published revision, the
        # exact value the failed seam received; no other viewer's private thought.
        entry = _turn_entry(app.store, sid)
        assert (entry["operation_id"], entry["revision"], entry["viewer_id"]) == (
            operation_id,
            1,
            "C1",
        )
        presentation_path = app.store.path(f"sessions/{sid}/presentation.json")
        assert SECRET not in presentation_path.read_text()
        assert seam.inputs == [control_seam_input]
        assert all(response.thought is None for response in control_seam_input.character_responses)

        model_calls = list(app.model.calls)
        state_bytes = app.store.path(f"sessions/{sid}/state.json").read_bytes()
        retained_bytes = presentation_path.read_bytes()

        seam.fail = False
        retried = await _retry(app, sid, operation_id)
        assert retried.status_code == 200, retried.text
        # Same presentation as the turn that never failed; the retry route has no `error`.
        assert retried.json() == _without_error(control_turn.json())
        assert seam.inputs == [control_seam_input, control_seam_input]
        assert app.model.calls == model_calls
        assert publishes.revisions == [1]
        assert app.store.path(f"sessions/{sid}/state.json").read_bytes() == state_bytes
        assert presentation_path.read_bytes() == retained_bytes

        # A retry is a read: repeatable, and a failing retry still says committed.
        again = await _retry(app, sid, operation_id)
        assert again.status_code == 200 and again.json() == retried.json()
        seam.fail = True
        failed_retry = await _retry(app, sid, operation_id)
        assert failed_retry.status_code == 503
        assert failed_retry.json()["operation_id"] == operation_id
        assert failed_retry.json()["committed"] is True
        seam.fail = False

        wrong = await _retry(app, sid, "op-wrong")
        assert (wrong.status_code, wrong.json()) == (409, SUPERSEDED)

        newer = await app.api.post(f"/session/{sid}/turn", json={"speech": "E o navio?"})
        assert newer.status_code == 200, newer.text
        newer_id = app.operation_ids[-1]
        assert newer_id != operation_id and publishes.revisions == [1, 2]
        stale = await _retry(app, sid, operation_id)
        assert (stale.status_code, stale.json()) == (409, SUPERSEDED)
        current = await _retry(app, sid, newer_id)
        assert current.status_code == 200
        assert current.json() == _without_error(newer.json())

        # Undo supersedes the retained turn as well (revision changed).
        undone = await app.api.post(f"/session/{sid}/undo")
        assert undone.status_code == 200 and undone.json()["undone"] is True
        after_undo = await _retry(app, sid, newer_id)
        assert (after_undo.status_code, after_undo.json()) == (409, SUPERSEDED)

        deleted = await app.api.delete(f"/session/{sid}")
        assert deleted.status_code == 200
        assert not presentation_path.exists()
        gone = await _retry(app, sid, newer_id)
        assert gone.status_code == 404
        assert gone.json()["error"] == "session_not_found"
    finally:
        await apps.close()


async def test_concurrent_retry_and_turn_share_the_session_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    timeline: list[str] = []
    seam = TurnSeam(timeline)
    monkeypatch.setattr(turn_output_seam, "run", seam.run)
    apps = Apps(tmp_path, timeline)
    try:
        app = await apps.open("lock")
        sid = await _start(app)
        seam.fail = True
        failed = await app.api.post(f"/session/{sid}/turn", json={"speech": "Boa noite, Bruno."})
        assert failed.status_code == 503
        first_id = app.operation_ids[-1]
        seam.fail = False

        # A retry inside its presentation holds the lock: the next turn calls no model
        # until the retry has finished.
        seam.gate = asyncio.Event()
        retry_task = asyncio.create_task(_retry(app, sid, first_id))
        await asyncio.wait_for(seam.entered.wait(), 5)
        calls_before = len(app.model.calls)
        turn_task = asyncio.create_task(
            app.api.post(f"/session/{sid}/turn", json={"speech": "E o navio?"})
        )
        await asyncio.sleep(0.05)
        assert not turn_task.done() and len(app.model.calls) == calls_before
        retry_exit = len(timeline)
        seam.gate.set()
        retried = await asyncio.wait_for(retry_task, 5)
        turned = await asyncio.wait_for(turn_task, 5)
        assert retried.status_code == 200 and turned.status_code == 200, turned.text
        assert timeline[retry_exit] == "seam:exit"
        assert timeline.index("model:narrator_turn", retry_exit) > retry_exit
        second_id = app.operation_ids[-1]
        seam.gate = None

        # A turn inside its Director call holds the lock: a retry of the previous turn
        # waits, then finds it superseded by the turn that committed meanwhile.
        app.model.gate = asyncio.Event()
        third_task = asyncio.create_task(
            app.api.post(f"/session/{sid}/turn", json={"speech": "Prefere a lareira?"})
        )
        await asyncio.wait_for(app.model.entered.wait(), 5)
        waiting_retry = asyncio.create_task(_retry(app, sid, second_id))
        await asyncio.sleep(0.05)
        assert not waiting_retry.done()
        app.model.gate.set()
        third = await asyncio.wait_for(third_task, 5)
        late = await asyncio.wait_for(waiting_retry, 5)
        assert third.status_code == 200, third.text
        assert (late.status_code, late.json()) == (409, SUPERSEDED)
        assert _turn_entry(app.store, sid)["operation_id"] == app.operation_ids[-1]
    finally:
        await apps.close()


async def test_boundary_errors_answer_the_source_wire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    timeline: list[str] = []
    seam = TurnSeam(timeline)
    monkeypatch.setattr(turn_output_seam, "run", seam.run)
    publishes = Publishes(monkeypatch)
    apps = Apps(tmp_path, timeline)

    async def refuse_input(initial: InputTexts) -> InputTexts:
        raise RuntimeError("input wrapper boom")

    try:
        app = await apps.open("wire")
        sid = await _start(app)
        publishes.revisions.clear()
        state_bytes = app.store.path(f"sessions/{sid}/state.json").read_bytes()

        # Input transform failure: before commit, nothing written, nothing to retry.
        with monkeypatch.context() as scoped:
            scoped.setattr(input_seam, "run", refuse_input)
            refused = await app.api.post(f"/session/{sid}/turn", json={"speech": "Oi"})
        assert refused.status_code == 503
        assert refused.json() == {
            "error": "engine_transform_failed",
            "detail": "The required input transformation failed. Try again.",
            "phase": "input",
            "operation": "turn",
            "operation_id": None,
            "committed": False,
        }
        assert publishes.revisions == [] and seam.inputs == []
        assert app.store.path(f"sessions/{sid}/state.json").read_bytes() == state_bytes
        assert not app.store.path(f"sessions/{sid}/presentation.json").exists()

        # Retention failure (unsupported document): the turn is committed, but there is
        # no operation id, so the frontend reloads instead of retrying (Source 3069-3072).
        app.store.write_json(
            f"sessions/{sid}/presentation.json", {"schema_version": 2, "operations": {}}
        )
        unretained = await app.api.post(f"/session/{sid}/turn", json={"speech": "Oi"})
        assert unretained.status_code == 503
        assert unretained.json() == {
            "error": "engine_transform_failed",
            "detail": OUTPUT_DETAIL,
            "phase": "output",
            "operation": "turn",
            "operation_id": None,
            "committed": True,
        }
        assert publishes.revisions == [1] and seam.inputs == []
        app.store.path(f"sessions/{sid}/presentation.json").unlink()

        # Suggestions: retained, not committed, retryable by operation id.
        async def refuse_suggestions(initial: SuggestionsPayload) -> SuggestionsPayload:
            raise RuntimeError("suggestions wrapper boom")

        with monkeypatch.context() as scoped:
            scoped.setattr(suggestions_seam, "run", refuse_suggestions)
            suggested = await app.api.post(f"/session/{sid}/suggest")
        assert suggested.status_code == 503
        suggest_id = app.operation_ids[-1]
        assert suggested.json() == {
            "error": "engine_transform_failed",
            "detail": OUTPUT_DETAIL,
            "phase": "output",
            "operation": "suggestions",
            "operation_id": suggest_id,
            "committed": False,
        }
        recovered = await app.api.get(
            f"/session/{sid}/presentation/suggestions", params={"operation_id": suggest_id}
        )
        assert recovered.status_code == 200
        assert recovered.json() == {
            "suggestions": [
                {"speech": item.speech, "thought": item.thought, "action": item.action}
                for item in (
                    MoveSuggestion("Vamos sentar.", "", ""),
                    MoveSuggestion("", "Observo.", "Olha a porta"),
                    MoveSuggestion("Que noite.", "", ""),
                )
            ]
        }

        # Undo's state presentation: published, yet reported `committed: false` like the
        # Source (`committed=operation == "turn"`), so the frontend reloads the view.
        async def refuse_state(initial: ReaderState) -> ReaderState:
            raise RuntimeError("state wrapper boom")

        with monkeypatch.context() as scoped:
            scoped.setattr(state_seam, "run", refuse_state)
            undone = await app.api.post(f"/session/{sid}/undo")
        assert undone.status_code == 503
        assert undone.json() == {
            "error": "engine_transform_failed",
            "detail": OUTPUT_DETAIL,
            "phase": "output",
            "operation": "state",
            "operation_id": None,
            "committed": False,
        }
        assert (await app.api.get(f"/session/{sid}/state")).json()["revision"] == 2
    finally:
        await apps.close()


def _projected_turn(summary: AutomaticCompactionSummary) -> TurnResult:
    first = TurnBeat(
        "Ana acena.",
        [ReaderCharacterResponse(ActorId("C2"), "an unfamiliar person", "Boa noite.", None, None)],
        [ActorId("C2"), "Narrator"],
        3,
    )
    last = TurnBeat("", [], ["Narrator"], 4)
    return TurnResult(
        narration=last.narration,
        character_responses=last.character_responses,
        next_speakers=last.next_speakers,
        turn_number=last.turn_number,
        beats=[first, last],
        burst_stop_reason=StopReason.NOTHING_ELIGIBLE,
        effective_input=EffectiveInputView("Oi", "", "acena"),
        automatic_compaction=summary,
        transformed_fields=("speech",),
    )


@pytest.mark.parametrize(
    "summary",
    [
        None,
        Report(
            "not_needed",
            "automatic",
            "Below threshold.",
            EstimatedTokens(10),
            TokenCount(90),
            TokenCount(100),
            0,
        ),
        Compacted(
            "automatic", "c1", 3, 8, 2, EstimatedTokens(95), TokenCount(90), TokenCount(100), 1
        ),
    ],
)
def test_retained_turn_round_trips_exactly(summary: AutomaticCompactionSummary) -> None:
    turn = _projected_turn(summary)
    encoded = encode_payload(turn)
    assert decode_payload("turn", json.loads(json.dumps(encoded))) == turn
    assert isinstance(encoded, dict)
    # The Source's retained turn payload: the turn response without `error`.
    assert set(encoded) == {
        "narration",
        "character_responses",
        "next_speakers",
        "beats",
        "burst_stop_reason",
        "turn_number",
        "effective_input",
        "transformed_fields",
        "automatic_compaction",
    }


def test_retained_turn_refuses_inexact_documents() -> None:
    encoded = encode_payload(_projected_turn(None))
    assert isinstance(encoded, dict)
    broken_documents: tuple[dict[str, JsonValue], ...] = (
        {**encoded, "error": None},
        {key: value for key, value in encoded.items() if key != "beats"},
        {**encoded, "burst_stop_reason": "budget"},
        {**encoded, "automatic_compaction": {"status": "compacted"}},
    )
    for broken in broken_documents:
        with pytest.raises(WireError):
            decode_payload("turn", broken)
