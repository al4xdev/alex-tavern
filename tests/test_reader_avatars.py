"""Reader portraits: only the viewer's own portrait, rechecked per request (source
src/reader_avatars.py). Another actor's linked avatar must never be read or served."""

from pathlib import Path

import httpx
import pytest
from test_diagnostics_http import _handler
from test_http_adapter import _deps, _id_counters, _runtime_for, _start_payload

from backend_frontend.http.app import create_app
from backend_logic.catalog.presets.avatar import run as avatar_run
from backend_logic.catalog.presets.avatar.contracts import Input as AvatarInput
from backend_logic.catalog.presets.contracts import StoredAvatar
from backend_logic.sessions.reader.avatars.contracts import Input, PortraitUnavailableError
from backend_logic.sessions.reader.avatars.run import run
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


async def test_only_the_viewers_own_portrait_is_listed_and_served(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested: list[str] = []

    async def fake_avatar(
        initial: AvatarInput, *, store: FileStore, assets: FileStore, locks: LockRegistry
    ) -> StoredAvatar:
        requested.append(initial.name)
        return StoredAvatar("image/webp", b"RIFF-" + initial.name.encode(), "0" * 64, 9)

    monkeypatch.setattr(avatar_run, "run", fake_avatar)
    assert avatar_run.run is fake_avatar

    new_op, new_sess, _ = _id_counters()
    character = {"mind": {"name": "X", "personality": "p"}, "body": {"name": "X"}}
    async with httpx.AsyncClient(transport=_handler([])) as model_client:
        runtime = _runtime_for(tmp_path, model_client)
        app = create_app(
            _deps(
                runtime,
                clock=lambda: "2026-12-01T00:00:00+00:00",
                new_operation_id=new_op,
                new_session_id=new_sess,
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as api:
            for name in ("ana-card", "bruno-card"):
                saved = await api.put(f"/presets/{name}", json={"character": character})
                assert saved.status_code == 200, saved.text
            payload = _start_payload() | {
                "character_preset_ids": {"C1": "ana-card", "C2": "bruno-card"}
            }
            started = await api.post("/session/start", json=payload)
            assert started.status_code == 200, started.text
            sid = started.json()["session_id"]

            listed = await api.get(f"/session/{sid}/avatars")
            assert listed.json() == {
                "avatars": [{"routingId": "C1", "url": f"/session/{sid}/avatars/C1"}]
            }
            own = await api.get(f"/session/{sid}/avatars/C1")
            assert own.status_code == 200
            assert own.content == b"RIFF-ana-card"
            other = await api.get(f"/session/{sid}/avatars/C2")
            assert other.status_code == 404
            assert other.json() == {"detail": "Portrait unavailable"}
            assert "bruno-card" not in requested

            with pytest.raises(PortraitUnavailableError):
                await run(
                    Input(SessionId(sid), ActorId("C2")),
                    store=runtime.store,
                    assets=runtime.store,
                    locks=runtime.locks,
                )
            assert "bruno-card" not in requested
            missing = await api.get("/session/nope/avatars")
            assert missing.status_code == 404
