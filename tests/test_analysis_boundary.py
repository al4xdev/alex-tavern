"""Protected, canonical analysis evidence stays distinct from viewer output."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from src import main
from src.llm import debug_log
from src.models import GameState, Player, Scene, game_state_to_dict
from src.store.locks import session_lock
from src.store.sessions import load_game, save_game, session_debug_path


@pytest.fixture
def game(monkeypatch, tmp_path):
    from src.store import sessions

    monkeypatch.setattr(sessions, "SESSIONS_DIR", tmp_path / "sessions")
    state = GameState(
        session_id="analysis-boundary",
        characters={},
        player=Player(controlled_character_id=""),
        scene=Scene(
            location="Private canonical place",
            time_of_day="night",
            present_characters=[],
            physical_facts={},
        ),
        story_summary="Canonical private history, not a presentation transform",
    )
    save_game(state)

    class Reader:
        async def get_state(self, session_id):
            async with session_lock(session_id):
                return load_game(session_id)

    monkeypatch.setattr(main, "_runtime", lambda: SimpleNamespace(runner=Reader()))
    return state


def headers():
    return {"X-Tavern-Token": main.ACCESS_TOKEN}


@pytest.mark.asyncio
async def test_analysis_requires_token_and_rejects_foreign_origin(game):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
    ) as client:
        for route in ("analysis_state", "analysis_debug"):
            path = f"/session/{game.session_id}/{route}"
            assert (await client.post(path, json={})).status_code == 403
            result = await client.post(
                path, json={}, headers={**headers(), "Origin": "https://attacker.example"}
            )
            assert result.status_code == 403


@pytest.mark.asyncio
async def test_analysis_returns_canonical_state_not_presentation(game):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
    ) as client:
        result = await client.post(f"/session/{game.session_id}/analysis_state", headers=headers())
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        assert result.json() == game_state_to_dict(game)
        assert (
            await client.post("/session/missing-analysis/analysis_state", headers=headers())
        ).status_code == 404


@pytest.mark.asyncio
async def test_debug_pages_preserve_all_records_and_do_not_mutate_session(game):
    for number in range(5):
        debug_log.log_turn_input(game.session_id, number, str(number), "", "", None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
    ) as client:
        offset = 0
        records = []
        while True:
            result = await client.post(
                f"/session/{game.session_id}/analysis_debug",
                json={"offset": offset, "limit": 2},
                headers=headers(),
            )
            assert result.status_code == 200
            assert result.headers["cache-control"] == "no-store"
            page = result.json()
            records.extend(page["entries"])
            if page["next_offset"] is None:
                break
            offset = page["next_offset"]
        assert [record["turn_number"] for record in records] == list(range(5))
        assert game_state_to_dict(load_game(game.session_id)) == game_state_to_dict(game)
        for body in ({"offset": -1}, {"limit": 0}, {"limit": 1001}, {"secret": "bad"}):
            result = await client.post(
                f"/session/{game.session_id}/analysis_debug", json=body, headers=headers()
            )
            assert result.status_code == 422
        assert (
            await client.post(
                "/session/missing-analysis/analysis_debug", json={}, headers=headers()
            )
        ).status_code == 404


@pytest.mark.asyncio
async def test_debug_analysis_waits_for_active_session_transaction(game):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
    ) as client:
        lock = session_lock(game.session_id)
        async with lock:
            pending = asyncio.create_task(
                client.post(
                    f"/session/{game.session_id}/analysis_debug", json={}, headers=headers()
                )
            )
            await asyncio.sleep(0)
            assert not pending.done()
        result = await asyncio.wait_for(pending, timeout=2)
        assert result.status_code == 200


def test_debug_analysis_refuses_corrupt_evidence(game):
    path = session_debug_path(game.session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"agent":"ok"}\nnot-json\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        debug_log.read_entries_page(game.session_id, 0, 10)


@pytest.mark.asyncio
async def test_replay_route_uses_runtime_and_protects_experiment(monkeypatch, game):
    calls = []
    owner = SimpleNamespace(server_config={"provider": "registered-plugin"})
    monkeypatch.setattr(main, "_runtime", lambda: owner)

    async def replay(runtime, session_id, request):
        calls.append((runtime, session_id, request))
        return {"runs": [{"content": '{"ok":true}'}], "transport": request.transport}

    monkeypatch.setattr(main, "replay_recorded_call", replay)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
    ) as client:
        path = f"/session/{game.session_id}/replay"
        body = {"agent": "director", "transport": "curl", "runs": 4}
        assert (await client.post(path, json=body)).status_code == 403
        assert (
            await client.post(
                path, json=body, headers={**headers(), "Origin": "https://attacker.example"}
            )
        ).status_code == 403
        for invalid in ({**body, "url": "https://attacker.example"}, {**body, "runs": 6}):
            assert (await client.post(path, json=invalid, headers=headers())).status_code == 422
        assert calls == []
        result = await client.post(path, json=body, headers=headers())
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        assert result.json()["transport"] == "curl"
        assert len(calls) == 1
        assert calls[0][0] is owner
        assert calls[0][1] == game.session_id
        assert calls[0][2].runs == 4


def test_debug_page_empty_and_bounds():
    assert debug_log.read_entries_page("no-analysis-log", 0, 5) == {
        "entries": [],
        "next_offset": None,
    }
    for offset, limit in ((-1, 1), (0, 0), (0, 1001)):
        with pytest.raises(ValueError):
            debug_log.read_entries_page("no-analysis-log", offset, limit)
