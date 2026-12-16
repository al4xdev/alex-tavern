"""Record a session through the real app, then replay it from its journal tape.

App A answers with the fake model; its journal becomes the replay_llm tape; app B,
whose model client reaches only that tape, is driven by replay_session from the
recorded turn_input lines. Matching outputs prove both readers use the current format.
"""

from pathlib import Path

import httpx
import pytest
import replay_llm
import replay_session
from playtest_harness import prepare_output_dir
from playtest_http import HTTPRunner
from tool_evidence import read_journal, session_files
from tools_fakes import asgi_client, fake_app, save_scenario


async def _record(root: Path, run_dir: Path) -> Path:
    async with fake_app(root) as app, asgi_client(app) as client:
        await save_scenario(client, "ana-bruno")
        runner = HTTPRunner(client, "http://app.invalid", prepare_output_dir(run_dir))
        await runner.initialize()
        session_id = await runner.start_session(
            {"scenario_name": "ana-bruno", "controlled_character_id": "C1"}
        )
        await runner.player_turn(
            session_id, speech="Boa noite.", thought="Cansada.", action="", force_speaker="C2"
        )
        await runner.player_turn(
            session_id, speech="", thought="", action="Senta-se.", force_speaker="C2"
        )
    return root / "sessions" / session_id / "debug.jsonl"


async def test_replay_round_trip_matches_recorded_outputs(tmp_path: Path) -> None:
    source = await _record(tmp_path / "a", tmp_path / "export")
    records = await replay_session.load_debug_records(source)
    turns = replay_session.build_recorded_turns_from_turn_inputs(records)
    assert [(turn.turn_number, turn.thought, turn.action) for turn in turns] == [
        (1, "Cansada.", ""),
        (2, "", "Senta-se."),
    ]
    entries = await replay_llm.load_replay_entries(source)
    tape_app = replay_llm.create_app(replay_llm.ReplayTape(entries))

    def tape_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=tape_app))

    async with (
        fake_app(tmp_path / "b", client_factory=tape_client) as app,
        asgi_client(app) as app_client,
        asgi_client(tape_app, "http://replay.invalid") as replay_client,
    ):
        await save_scenario(app_client, "ana-bruno")
        result = await replay_session.replay_and_compare(
            app_client=app_client,
            replay_client=replay_client,
            app_url="http://app.invalid",
            scenario="ana-bruno",
            turns=turns,
            source_records=records,
            run_dir=tmp_path / ".dumps" / "replay",
        )
    assert result["matches"] is True, result
    assert result["turns_replayed"] == 2
    status = result["replay_status"]
    assert isinstance(status, dict) and status["remaining"] == 0
    replayed = tmp_path / ".dumps" / "replay" / "sessions" / str(result["session_id"])
    assert len(await read_journal(session_files(replayed))) > 0


async def test_replay_tape_cursor_and_strict_mismatch(tmp_path: Path) -> None:
    source = await _record(tmp_path / "a", tmp_path / "export")
    entries = await replay_llm.load_replay_entries(source)
    assert entries[0].agent == "director"
    app = replay_llm.create_app(replay_llm.ReplayTape(entries))
    async with asgi_client(app, "http://replay.invalid") as client:
        status = (await client.get("/replay/status")).json()
        assert status["total"] == len(entries) and status["cursor"] == 0
        assert entries[0].response not in str(status)
        plain = await client.post("/v1/chat/completions", json={"model": "m", "messages": []})
        assert plain.status_code == 409 and "mismatch" in plain.json()["detail"]
        structured = await client.post(
            "/v1/chat/completions",
            json={"model": "m", "response_format": {"type": "json_schema"}},
        )
        assert structured.status_code == 200
        assert structured.json()["choices"][0]["message"]["content"] == entries[0].response
        assert (await client.post("/replay/seek/999")).status_code == 422
        end = (await client.post(f"/replay/seek/{len(entries)}")).json()
        assert end["remaining"] == 0 and end["next"] is None
        exhausted = await client.post(
            "/v1/chat/completions", json={"response_format": {"type": "json_schema"}}
        )
        assert exhausted.status_code == 409 and "exhausted" in exhausted.json()["detail"]
        assert (await client.post("/replay/reset")).json()["cursor"] == 0


async def test_replay_inputs_are_strict(tmp_path: Path) -> None:
    with pytest.raises(replay_llm.ReplayFixtureError):
        await replay_llm.load_replay_entries(tmp_path / "not-a-session" / "debug.jsonl")
    sessions = tmp_path / "sessions" / "s1"
    sessions.mkdir(parents=True)
    (sessions / "debug.jsonl").write_text("not json\n", encoding="utf-8")
    with pytest.raises(replay_llm.ReplayFixtureError):
        await replay_llm.load_replay_entries(sessions / "debug.jsonl")
    with pytest.raises(replay_session.ReplaySessionError, match="corrupt|Invalid"):
        await replay_session.load_debug_records(sessions / "debug.jsonl")
    with pytest.raises(replay_session.ReplaySessionError, match="no turn_input"):
        replay_session.build_recorded_turns_from_turn_inputs([])
    assert replay_session.first_difference({"a": [1, 2]}, {"a": [1, 3]}) == (
        "$.a[1]: expected 2, got 3"
    )
