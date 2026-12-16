"""Autonomous burst, drive scheduler, speech admission and reply zone audience.

Ref anchors: runner.player_turn burst loop (991-1449), _resolve_beat_hint (1741-1829),
_admissible_speech_intents (2518-2592), _append_history zone recompute (4314-4331).
"""

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx
from test_character_queue_and_suggestions import _caller
from test_compaction_manual import SID
from test_compaction_restore import Harness
from test_player_turn_s28e2 import (
    SETTINGS,
    _clock,
    _json_reply,
    _narrator_payload,
    _operation_id,
    _rt_store,
    _schema_name,
    _setup_state,
)
from test_runtime_binding_connections import runtime_for

from backend_logic.runtime.config.application.contracts import (
    AutoEventPolicy,
    AutonomousBeatLimit,
    Probability,
)
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.turn.execute.contracts import (
    AutonomousBurstRecord,
    DirectorStageRecord,
    DriveSchedulerRecord,
    TurnSinks,
)
from backend_logic.sessions.turn.execute.contracts import Input as ExecuteInput
from backend_logic.sessions.turn.execute.run import run as execute_turn
from backend_logic.sessions.turn.input.contracts import InputTexts, Submission
from backend_logic.sessions.turn.speakers.contracts import SpeechDropReason
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.fronts.resolution.contracts import StopReason
from backend_logic.world.scene.contracts import Scene

SEED = "Um sino distante soa tres vezes sobre a taverna."


@dataclass
class _Log[T]:
    entries: list[T] = field(default_factory=list)

    def record(self, entry: T) -> None:
        self.entries.append(entry)


def _body(req: httpx.Request) -> str:
    return req.content.decode()


async def test_skip_burst_fires_drive_seed_and_stops_when_nothing_is_eligible(
    tmp_path: Path,
) -> None:
    run = Harness(tmp_path)
    state = _setup_state(run)
    # No pending decision or undelivered event: only the skip's own request is eligible.
    state.front_state = FrontState(0, [], [], [], None)
    run.write(state)
    seen: list[str] = []
    narrator_bodies: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        seen.append(schema)
        if schema == "drive_event_seed":
            return _json_reply({"source_thread": "o sino", "event": SEED, "expected_delta": "x"})
        if schema == "narrator_turn":
            narrator_bodies.append(_body(req))
            payload = _narrator_payload(next_speakers=["Bruno"])
            assert isinstance(payload, dict)
            payload["manifested_event_index"] = 0
            return _json_reply(payload)
        if schema == "prose_narration":
            return _json_reply({"narration": "O sino ecoa pela taverna."})
        if schema == "character_response":
            return _json_reply({"speech": "Ouviram isso?", "thought": None, "action_intent": None})
        return httpx.Response(400, json={"error": schema})

    drives: _Log[DriveSchedulerRecord] = _Log()
    bursts: _Log[AutonomousBurstRecord] = _Log()
    stages: _Log[DirectorStageRecord] = _Log()
    settings = replace(
        SETTINGS,
        auto_events=AutoEventPolicy(True, Probability(1.0), Probability(0.0), Probability(1.0)),
        autonomous_burst_max_beats=AutonomousBeatLimit(3),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await execute_turn(
            ExecuteInput(
                SessionId(SID),
                Submission(InputTexts("", "", "", ""), None, True, None, None),
                settings,
            ),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime_for(_rt_store(tmp_path), client)),
            clock=_clock,
            new_operation_id=_operation_id,
            sinks=TurnSinks(drive_scheduler=drives, autonomous_burst=bursts, director_stage=stages),
        )

    assert seen[0] == "drive_event_seed"
    assert SEED in narrator_bodies[0]
    assert [d.decision.fired for d in drives.entries] == [True]
    assert drives.entries[0].event_seed == SEED
    # One accepted beat; the next scheduler round has no eligible work.
    assert len(result.beats) == 1
    assert result.burst_stop_reason == StopReason.NOTHING_ELIGIBLE
    assert result.narration == result.beats[0].narration
    assert [b.beat_count for b in bursts.entries] == [1]
    assert bursts.entries[0].stop_reason == StopReason.NOTHING_ELIGIBLE
    assert [s.stage for s in stages.entries] == [
        "preparation",
        "generation",
        "admission",
        "presentation",
        "resolution_total",
    ]
    # A manifested world event resets the quiet counter.
    assert run.read().turns_since_injected_event == 0


async def test_controlled_actor_audible_speech_is_refused_before_admission(
    tmp_path: Path,
) -> None:
    run = Harness(tmp_path)
    run.write(_setup_state(run))

    def handle(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        if schema == "narrator_turn":
            return _json_reply(
                _narrator_payload(
                    next_speakers=["Bruno"],
                    perception_events=[
                        {
                            "event_kind": "audible_speech",
                            "subject_id": "Ana",
                            "content": "Vamos embora agora.",
                            "witness_ids": ["Bruno", "Caio"],
                        }
                    ],
                )
            )
        if schema == "prose_narration":
            return _json_reply({"narration": "A taverna segue barulhenta."})
        if schema == "character_response":
            return _json_reply({"speech": "Certo.", "thought": None, "action_intent": None})
        return httpx.Response(400, json={"error": schema})

    drops: list[tuple[str, int, ActorId, SpeechDropReason]] = []

    def on_drop(
        session_id: SessionId, turn: int, subject: ActorId, reason: SpeechDropReason, _: str
    ) -> None:
        drops.append((session_id, turn, subject, reason))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        await execute_turn(
            ExecuteInput(
                SessionId(SID),
                Submission(InputTexts("Oi", "", "", ""), None, False, None, None),
                SETTINGS,
            ),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime_for(_rt_store(tmp_path), client)),
            clock=_clock,
            new_operation_id=_operation_id,
            sinks=TurnSinks(on_speech_drop=on_drop),
        )

    assert drops == [(SID, 1, ActorId("C1"), "agency")]
    stored = run.read()
    # The refused utterance is neither a front event nor completion evidence.
    assert all("Vamos embora" not in event.content for event in stored.front_state.events)


async def test_character_reply_audience_is_recomputed_from_the_zone_graph(
    tmp_path: Path,
) -> None:
    """Never widen a zone audience: Caio, in a zone that cannot hear the hall, gets
    nothing of Bruno's public reply (ref _append_history 4314-4331)."""
    run = Harness(tmp_path)
    state = _setup_state(run)
    state.scene = Scene(
        location="A wooden tavern.",
        time_of_day="evening",
        present_characters=[ActorId("C1"), ActorId("C2"), ActorId("C3")],
        physical_facts={},
        zones={"hall": [], "cellar": []},
        positions={ActorId("C1"): "hall", ActorId("C2"): "hall", ActorId("C3"): "cellar"},
    )
    run.write(state)

    def handle(req: httpx.Request) -> httpx.Response:
        schema = _schema_name(req)
        if schema == "narrator_turn":
            payload = _narrator_payload(
                next_speakers=["Bruno"],
                perception_events=[
                    {
                        "event_kind": "observation",
                        "subject_id": "Ana",
                        "content": "Ana acena para Bruno.",
                        "witness_ids": ["Bruno"],
                    }
                ],
            )
            assert isinstance(payload, dict)
            payload["scene_blocking"] = {
                "character_zones": {"Ana": "hall", "Bruno": "hall", "Caio": "cellar"},
                "action_location": "hall",
                "spatial_constraints": [],
                "destination_reachable_this_beat": True,
            }
            return _json_reply(payload)
        if schema == "prose_narration":
            return _json_reply({"narration": "Bruno se aproxima do balcao."})
        if schema == "character_response":
            return _json_reply(
                {"speech": "Boa noite, Ana.", "thought": None, "action_intent": "Ele acena."}
            )
        return httpx.Response(400, json={"error": schema, "body": json.loads(req.content)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        await execute_turn(
            ExecuteInput(
                SessionId(SID),
                Submission(InputTexts("Oi, Bruno.", "", "", ""), None, False, None, None),
                SETTINGS,
            ),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime_for(_rt_store(tmp_path), client)),
            clock=_clock,
            new_operation_id=_operation_id,
        )

    records = run.read().history.inputs[-1].records
    replies = [r for r in records if r.speaker == ActorId("C2")]
    assert {r.content_type for r in replies} == {"speech", "action"}
    for reply in replies:
        assert reply.audience == [ActorId("C1")]
        assert reply.audience_origin == "zone"
