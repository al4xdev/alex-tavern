"""ChatGPT OAuth inside the real application of its compiled workspace.

The wrapped built-in providers seam registers the provider before configuration; the wrapped
router seam mounts the control plane at `/plugins/codex-oauth`. A session's opening
suggestions go through the core logical call: config admission, catalog-checked credentials,
the streamed Responses request, the mocked SSE exchange and the ledger extraction.
"""

import json
import time
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.codex_oauth import PLUGIN_ID, managers
from backend_logic.extensions.codex_oauth.contracts import (
    BASE_URL,
    CATALOG_ENDPOINT,
    SCOPE,
    Accounts,
    Grant,
    Registration,
)
from backend_logic.extensions.codex_oauth.oauth import store
from openai_fakes import RESPONSES, FakeOpenAI, sse

from backend_frontend.http.extensions import run as routers
from backend_frontend.http.server import open_app
from backend_logic.plugins.space import run as space
from backend_logic.plugins.space.configure import run as configure_spaces
from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.runtime.providers.builtin import run as builtin
from backend_logic.storage.files import JsonValue

MODEL = "gpt-5.1-codex"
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
async def account(spaces: Path) -> AsyncIterator[Path]:
    path = space.run(PLUGIN_ID).storage_root() / "oauth.json"
    now = time.time()
    grant = Grant(
        "access-1", "refresh-1", "id-1", tuple(SCOPE.split()), now + 3600, now + 3000, now
    )
    registration = Registration("registration-0001", "client-1", "user", None, "ChatGPT 1", grant)
    store.persist(
        path,
        Accounts(store.fresh().host_id, "registration-0001", {"registration-0001": registration}),
    )
    yield path
    await managers.close()
    store.persist(path, store.fresh())


def test_the_seams_carry_the_provider_and_the_router_after_the_core() -> None:
    assert [provider.name for provider in builtin.run()] == ["llama_cpp", "deepseek", "codex_oauth"]
    assert [item.plugin_id for item in routers.run()] == [PLUGIN_ID]


async def test_opening_suggestions_through_chatgpt(tmp_path: Path, account: Path) -> None:
    openai = FakeOpenAI(
        stream=sse(
            {"type": "response.created", "response": {"id": "resp_1", "status": "in_progress"}},
            {
                "type": "response.output_item.done",
                "output_index": 0,
                "item": {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "phase": "final_answer",
                    "content": [{"type": "output_text", "text": json.dumps(SUGGESTIONS)}],
                },
            },
            {
                "type": "response.completed",
                "response": {"id": "resp_1", "status": "completed", "output": []},
            },
        )
    )
    async with (
        open_app(data_root=tmp_path / "data", client_factory=openai.client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        headers = {"X-Tavern-Token": (await api.get("/bootstrap")).json()["access_token"]}
        public = (await api.get("/config")).json()
        provider = public["providers"]["codex_oauth"]
        assert provider["api_base"] == BASE_URL and provider["model"] == ""
        assert not any(key.startswith("api_key") for key in provider)

        # Signing in never switches providers: the owner saves the choice explicitly.
        public["active_provider"] = "codex_oauth"
        provider["model"] = MODEL
        saved = await api.put("/config", json=public, headers=headers)
        assert saved.status_code == 200, saved.text

        started = await api.post("/session/start", json=START, headers=headers)
        session_id = started.json()["session_id"]
        openings = await api.post(f"/session/{session_id}/opening-suggestions", headers=headers)
        assert openings.status_code == 200, openings.text
        assert len(openings.json()["suggestions"]) == 3

        assert [seen.authorization for seen in openai.gets(CATALOG_ENDPOINT)] == ["Bearer access-1"]
        (call,) = openai.posts(RESPONSES)
        assert call.authorization == "Bearer access-1"
        body = call.body
        assert isinstance(body, dict)
        assert body["stream"] is True and body["store"] is False and body["model"] == MODEL
        assert "max_output_tokens" not in body and "max_tokens" not in body
        messages = body["input"]
        assert isinstance(messages, list) and isinstance(messages[0], dict)
        assert messages[0]["role"] == "developer"

        evidence = await api.get(f"/session/{session_id}/debug_log")
        assert evidence.status_code == 200
        for secret in ("access-1", "refresh-1", "id-1"):
            assert secret not in evidence.text


async def test_control_plane_is_guarded_private_and_does_not_echo(
    tmp_path: Path, account: Path
) -> None:
    openai = FakeOpenAI()
    async with (
        open_app(data_root=tmp_path / "data", client_factory=openai.client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        prefix = "/plugins/codex-oauth/oauth"
        # The control plane's own OpenAI client (the manager's), mocked like the app's.
        managers.current().client_factory = openai.client
        assert (await api.post(f"{prefix}/status", json={})).status_code == 403
        headers = {"X-Tavern-Token": (await api.get("/bootstrap")).json()["access_token"]}

        status = await api.post(f"{prefix}/status", json={}, headers=headers)
        assert status.status_code == 200 and status.headers["cache-control"] == "no-store"
        document = status.json()
        assert document["connected"] is True
        assert document["active_registration"] == "registration-0001"
        assert "access-1" not in status.text and "client-1" not in status.text

        probe = "PROBE-<script>"
        invalid = await api.post(
            f"{prefix}/start", json={"registration_id": probe}, headers=headers
        )
        assert invalid.status_code == 422 and probe not in invalid.text
        extra = await api.post(f"{prefix}/status", json={"flow_id": None, "x": 1}, headers=headers)
        assert extra.status_code == 422

        models = await api.post(f"{prefix}/models", headers=headers)
        assert models.json() == {"models": [{"id": MODEL, "name": "GPT-5.1 Codex"}]}

        disconnected = await api.post(f"{prefix}/disconnect", headers=headers)
        assert disconnected.status_code == 200
        assert disconnected.json()["connected"] is False
        stored = json.loads(account.read_text())
        assert stored["registrations"]["registration-0001"]["tokens"] is None
