"""`dev.alex-tavern.language` in its compiled workspace: scope + language around the real core.

The configuration is changed through the real `/config` route over a temporary data root;
a command (the commands seam, wrapped by scope) stands in for a dependent plugin's wrapper.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.language import LanguageUnavailableError, configured

from backend_frontend.http.server import open_app
from backend_logic.commands.contracts import (
    Command,
    CommandContext,
    CommandName,
    CommandRequest,
    Descriptor,
    LocalizedTerms,
    LocalizedText,
    ResultKind,
)
from backend_logic.commands.registry import run as registering
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

START: dict[str, JsonValue] = {
    "characters": {
        "C1": {"mind": {"name": "Ana", "personality": "observant"}, "body": {"name": "Ana"}},
    },
    "scene": {
        "location": "A harbour tavern",
        "time_of_day": "evening",
        "present_characters": ["C1", "Player"],
    },
    "controlled_character_id": "C1",
}


def _refuse_model(request: httpx.Request) -> httpx.Response:
    return httpx.Response(400, json={"error": "no model call is expected here"})


def _model_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(_refuse_model))


@asynccontextmanager
async def served(data_root: Path) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, str]]]:
    async with (
        open_app(data_root=data_root, client_factory=_model_client) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as api,
    ):
        token = (await api.get("/bootstrap")).json()["access_token"]
        assert isinstance(token, str)
        yield api, {"X-Tavern-Token": token}


async def configure(api: httpx.AsyncClient, headers: dict[str, str], language: str) -> None:
    document = (await api.get("/config")).json()
    assert isinstance(document, dict)
    response = await api.put("/config", json={**document, "language": language}, headers=headers)
    assert response.status_code == 200, response.text


def _text(value: str) -> LocalizedText:
    return LocalizedText(value, value)


async def test_the_configured_language_follows_the_runtime_configuration(
    tmp_path: Path,
) -> None:
    async with served(tmp_path) as (api, headers):
        assert configured() == "Portuguese"  # the core default
        await configure(api, headers, "  English ")
        assert configured() == "English"
        await configure(api, headers, "")
        assert configured() == ""  # no language instruction, never a Portuguese fallback


async def test_one_operation_keeps_the_language_it_first_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    async with served(tmp_path) as (api, headers):

        async def handler(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
            seen.append(configured())
            await configure(api, headers, "English")
            seen.append(configured())
            return {}

        descriptor = Descriptor(
            CommandName("language"),
            _text("Language"),
            _text("Read the language."),
            "globe",
            LocalizedTerms((), ()),
            LocalizedTerms((), ()),
            (),
            ResultKind("dev.alex-tavern.language-tests/language"),
        )

        def registry() -> tuple[Command, ...]:
            return (
                Command(
                    PluginId("dev.alex-tavern.language-tests"),
                    "Tests",
                    "1.0.0",
                    descriptor,
                    handler,
                ),
            )

        monkeypatch.setattr(registering, "run", registry)
        response = await api.post("/session/start", json=START, headers=headers)
        assert response.status_code == 200, response.text
        session_id = response.json()["session_id"]
        executed = await api.post(
            f"/session/{session_id}/commands/language", json={}, headers=headers
        )
        assert executed.status_code == 200, executed.text
        after = configured()

    assert seen == ["Portuguese", "Portuguese"]
    assert after == "English"


def test_without_a_serving_application_there_is_no_language() -> None:
    with pytest.raises(LanguageUnavailableError):
        configured()
