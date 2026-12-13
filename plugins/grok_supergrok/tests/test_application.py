"""SuperGrok inside the real application of its compiled workspace.

The wrapped built-in providers seam registers the provider before configuration; the wrapped
router seam mounts the control plane at `/plugins/grok-supergrok`. A session's opening
suggestions then go through the core logical call: config admission, catalog-checked
credentials, Responses preparation, the mocked exchange and extraction.
"""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.grok_supergrok import PLUGIN_ID, managers
from backend_logic.extensions.grok_supergrok.contracts import BASE_URL, CATALOG_ENDPOINT, Tokens
from backend_logic.extensions.grok_supergrok.oauth import store
from xai_fakes import FakeXai

from backend_frontend.http.extensions import run as routers
from backend_frontend.http.server import open_app
from backend_logic.plugins.space import run as space
from backend_logic.plugins.space.configure import run as configure_spaces
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.runtime.providers.builtin import run as builtin
from backend_logic.storage.files import JsonValue

MODEL = "grok-4.20-0309-non-reasoning"
RESPONSES = f"{BASE_URL}/responses"
SUGGESTIONS: JsonValue = {
    "suggestions": [
        {
            "event": f"A gust of wind slams door number {index} open.",
            "conversation_hook": "Whoever notices the door has reason to comment.",
        }
        for index in range(3)
    ]
}
START: dict[str, JsonValue] = {
    "characters": {
        "C1": {"mind": {"name": "Ana", "personality": "observant"}, "body": {"name": "Ana"}},
        "C2": {"mind": {"name": "Bruno", "personality": "guarded"}, "body": {"name": "Bruno"}},
    },
    "scene": {
        "location": "A harbour tavern",
        "time_of_day": "evening",
        "present_characters": ["C1", "C2", "Player"],
    },
    "controlled_character_id": "C1",
}


@pytest.fixture(scope="session")
def spaces(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # Plugin spaces are process-wide (configured once by the boot); one root per test run.
    root = tmp_path_factory.mktemp("spaces")
    configure_spaces.run(SpaceSetup(data_root=root))
    return root


@pytest.fixture
async def grant(spaces: Path) -> AsyncIterator[Path]:
    path = space.run(PLUGIN_ID).storage_root() / "oauth.json"
    store.persist(path, Tokens("access-1", "refresh-1", 4e10, 4e10))
    yield path
    await managers.close()
    store.persist(path, None)


def answering(xai: FakeXai) -> None:
    reply: JsonValue = {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": json.dumps(SUGGESTIONS)}],
            }
        ],
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    xai.script(RESPONSES, (200, reply))


def test_the_seams_carry_the_provider_and_the_router_after_the_core() -> None:
    assert [provider.name for provider in builtin.run()] == [
        "llama_cpp",
        "deepseek",
        "grok_supergrok",
    ]
    assert [item.plugin_id for item in routers.run()] == [PLUGIN_ID]


async def test_opening_suggestions_through_supergrok(tmp_path: Path, grant: Path) -> None:
    xai = FakeXai()
    answering(xai)
    async with (
        open_app(data_root=tmp_path / "data", client_factory=xai.client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        token = (await api.get("/bootstrap")).json()["access_token"]
        headers = {"X-Tavern-Token": token}
        public = (await api.get("/config")).json()
        provider = public["providers"]["grok_supergrok"]
        assert provider["api_base"] == BASE_URL and provider["model"] == ""
        assert not any(key.startswith("api_key") for key in provider)

        # Login never switches providers: the owner saves the choice explicitly.
        public["active_provider"] = "grok_supergrok"
        provider["model"] = MODEL
        saved = await api.put("/config", json=public, headers=headers)
        assert saved.status_code == 200, saved.text
        assert "access-1" not in saved.text

        started = await api.post("/session/start", json=START, headers=headers)
        assert started.status_code == 200, started.text
        session_id = started.json()["session_id"]
        openings = await api.post(f"/session/{session_id}/opening-suggestions", headers=headers)
        assert openings.status_code == 200, openings.text
        assert len(openings.json()["suggestions"]) == 3

        catalog = xai.gets(CATALOG_ENDPOINT)
        calls = xai.posts(RESPONSES)
        assert [item.authorization for item in catalog] == ["Bearer access-1"]
        assert len(calls) == 1 and calls[0].authorization == "Bearer access-1"
        body = calls[0].body
        assert isinstance(body, dict)
        assert body["model"] == MODEL and body["store"] is False and body["stream"] is False
        text = body["text"]
        assert isinstance(text, dict) and isinstance(text["format"], dict)
        assert text["format"]["name"] == "scenario_opening_suggestions"
        assert text["format"]["strict"] is True
        assert "messages" not in body and isinstance(body["input"], list)

        evidence = await api.get(f"/session/{session_id}/debug_log")
        assert evidence.status_code == 200
        assert "access-1" not in evidence.text and "refresh-1" not in evidence.text
        assert "access-1" not in (await api.get("/config")).text


async def test_control_plane_is_guarded_private_and_does_not_echo(
    tmp_path: Path, grant: Path
) -> None:
    xai = FakeXai()
    async with (
        open_app(data_root=tmp_path / "data", client_factory=xai.client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        prefix = "/plugins/grok-supergrok/oauth"
        assert (await api.post(f"{prefix}/status")).status_code == 403
        token = (await api.get("/bootstrap")).json()["access_token"]
        headers = {"X-Tavern-Token": token}

        status = await api.post(f"{prefix}/status", headers=headers)
        assert status.status_code == 200
        assert status.headers["cache-control"] == "no-store"
        assert status.json() == {
            "connected": True,
            "expires_at": 4e10,
            "subscription_verified": False,
            "error": None,
        }

        probe = "PROBE-not-a-flow-id"
        invalid = await api.post(f"{prefix}/flow", json={"flow_id": probe}, headers=headers)
        assert invalid.status_code == 422
        assert invalid.json() == {"error": "invalid_request", "detail": "Invalid OAuth request."}
        assert probe not in invalid.text
        unknown = await api.post(f"{prefix}/flow", json={"flow_id": "f" * 43}, headers=headers)
        assert unknown.status_code == 404
        assert unknown.headers["cache-control"] == "no-store"

        # The router's manager is the provider's manager: one owner of the grant.
        assert managers.current() is managers.current()
        disconnected = await api.post(f"{prefix}/disconnect", headers=headers)
        assert disconnected.json() == {"connected": False}
        assert json.loads(grant.read_text()) is None
        login_required = await api.post(f"{prefix}/models", headers=headers)
        assert login_required.status_code == 401
        assert login_required.json()["error"] == "login_required"
