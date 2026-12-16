"""OpenRouter in its compiled workspace: provider ports and the real application."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from backend_logic.extensions.openrouter import Provider

from backend_frontend.http.server import open_app
from backend_logic.llm.credentials.contracts import ResolutionError
from backend_logic.llm.providers.endpoint.contracts import EndpointError
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    Fresh,
    JsonObject,
    JsonSchema,
    Message,
    PreparationError,
    PreparedRequest,
    RequestBody,
    ResponseContract,
    SchemaName,
    Text,
)
from backend_logic.llm.request.prepare.run import run as prepare
from backend_logic.llm.response.extract.contracts import ExtractionError
from backend_logic.llm.structured.schema.contracts import SchemaDocument
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.target.contracts import (
    ApiBase,
    EffectiveTarget,
    ModelName,
    TargetConfiguration,
)
from backend_logic.llm.transport.envelope.contracts import JsonEnvelope
from backend_logic.runtime.config.application.contracts import (
    ApplicationSettings,
    AutoEventPolicy,
    AutonomousBeatLimit,
    CompactionPolicy,
    Probability,
    RecentTurnCount,
    StoryDirection,
    ThresholdPercent,
)
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderSettings,
    Secret,
    SecretName,
    SentenceCount,
    TimeoutSeconds,
    TokenCount,
    WordCount,
)
from backend_logic.runtime.providers.builtin import run as builtin
from backend_logic.storage.files import JsonValue

TARGET = EffectiveTarget(
    ProviderId("openrouter"),
    ModelName("deepseek/deepseek-chat"),
    ApiBase("https://openrouter.ai/api/v1"),
    False,
)
SCHEMA = SchemaDocument(
    {
        "type": "object",
        "properties": {"speech": {"type": "string"}},
        "required": ["speech"],
        "additionalProperties": False,
    }
)
KEY = "sk-or-test-key-0123"
COMPLETIONS = "https://openrouter.ai/api/v1/chat/completions"


def prepared(response: ResponseContract, target: EffectiveTarget = TARGET) -> PreparedRequest:
    messages = (Message("system", "Context only"), Message("user", "Visible."))
    fresh = Fresh(target, messages, response, TokenCount(64), "English")
    return prepare(fresh, adapter=Provider()).request


def test_the_seam_registers_openrouter_after_the_core() -> None:
    assert [provider.name for provider in builtin.run()] == ["llama_cpp", "deepseek", "openrouter"]


def test_chat_completions_body_passes_the_requested_format_through() -> None:
    schema = prepared(JsonSchema(SchemaName("speech"), decode_schema(SCHEMA)))
    assert schema.destination == AbsoluteEndpoint(COMPLETIONS)
    assert schema.body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "speech", "schema": SCHEMA},
    }
    assert schema.body["max_tokens"] == 64 and schema.body["stream"] is False
    assert schema.body["messages"] == [
        {"role": message.role, "content": message.content}
        for message in schema.effective_messages
        if isinstance(message, Message)
    ]
    assert "thinking" not in schema.body
    assert prepared(JsonObject()).body["response_format"] == {"type": "json_object"}
    assert "response_format" not in prepared(Text()).body


def test_site_root_base_gains_the_api_path_and_only_openrouter_is_allowed() -> None:
    root = replace(TARGET, api_base=ApiBase("https://openrouter.ai"))
    assert prepared(Text(), root).destination == AbsoluteEndpoint(COMPLETIONS)
    for base in ("http://openrouter.ai/api/v1", "https://evil.example.com/api/v1"):
        with pytest.raises(EndpointError):
            Provider().validate_endpoint(base)
        with pytest.raises(PreparationError):
            prepared(Text(), replace(TARGET, api_base=ApiBase(base)))


@pytest.mark.parametrize(
    "change",
    [{"stream": True}, {"max_tokens": 65}, {"model": "x"}, {"response_format": {"type": "x"}}],
)
def test_verification_rejects_a_tampered_recorded_body(change: dict[str, JsonValue]) -> None:
    request = prepared(JsonObject())
    Provider().verify(request, target=TARGET)
    with pytest.raises(PreparationError):
        Provider().verify(
            replace(request, body=RequestBody({**request.body, **change})), target=TARGET
        )


def configuration(key: str | None) -> TargetConfiguration:
    settings = ProviderSettings(
        TARGET.api_base,
        TARGET.model,
        TokenCount(131072),
        TokenCount(24576),
        TokenCount(12288),
        WordCount(150),
        SentenceCount(3),
        TokenCount(2048),
        TimeoutSeconds(90.0),
    )
    application = ApplicationSettings(
        "English",
        CompactionPolicy(RecentTurnCount(4), False, ThresholdPercent(80)),
        AutoEventPolicy(False, Probability(0.0), Probability(0.0), Probability(0.0)),
        AutonomousBeatLimit(1),
        StoryDirection(False, False),
    )
    secrets = {} if key is None else {SecretName("api_key"): Secret(key)}
    extension = Provider().admit_extension({}, common=settings)
    return TargetConfiguration(TARGET, application, settings, secrets, extension)


def test_static_key_credentials_with_attribution_headers() -> None:
    async def work() -> None:
        async with httpx.AsyncClient() as client:
            credentials = await Provider().resolve(configuration(KEY), client=client, rejected=None)
            empty = await Provider().resolve(configuration(""), client=client, rejected=None)
            with pytest.raises(ResolutionError):
                await Provider().resolve(configuration(None), client=client, rejected=None)
        assert credentials.headers == {
            "Authorization": f"Bearer {KEY}",
            "HTTP-Referer": "https://github.com/al4xdev/alex-tavern",
            "X-Title": "Alex Tavern",
        }
        assert credentials.sensitive_values == (KEY,)
        assert credentials.refreshable is False
        assert KEY not in repr(credentials)
        assert empty.headers == {} and empty.sensitive_values == ()

    asyncio.run(work())


def test_extraction_reads_the_first_choice_without_cache_metrics() -> None:
    usage: JsonValue = {"prompt_tokens": 10, "completion_tokens": 5, "prompt_cache_hit_tokens": 4}
    extracted = Provider().extract(
        JsonEnvelope({"choices": [{"message": {"content": "response text"}}], "usage": usage})
    )
    assert extracted.content == "response text"
    assert extracted.usage == usage
    assert extracted.cache_hit_tokens is None and extracted.cache_miss_tokens is None
    with pytest.raises(ExtractionError):
        Provider().extract(JsonEnvelope({"choices": []}))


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
SUGGESTIONS: JsonValue = {
    "suggestions": [
        {
            "event": f"A gust of wind slams door number {index} open.",
            "conversation_hook": "Whoever notices the door has reason to comment.",
        }
        for index in range(3)
    ]
}


async def test_config_secret_stays_server_side_and_drives_a_real_call(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        content = json.dumps(SUGGESTIONS)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    def factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handle))

    async with (
        open_app(data_root=tmp_path / "data", client_factory=factory) as app,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        headers = {"X-Tavern-Token": (await api.get("/bootstrap")).json()["access_token"]}
        public = (await api.get("/config")).json()
        assert public["providers"]["openrouter"]["api_key_configured"] is False
        assert "api_key" not in public["providers"]["openrouter"]

        # Activating without a key is refused by config admission.
        public["active_provider"] = "openrouter"
        refused = await api.put("/config", json=public, headers=headers)
        assert refused.status_code == 422

        public["providers"]["openrouter"]["api_key"] = KEY
        saved = await api.put("/config", json=public, headers=headers)
        assert saved.status_code == 200, saved.text
        assert KEY not in saved.text
        stored = saved.json()
        assert stored["providers"]["openrouter"]["api_key_configured"] is True

        # A blank submitted secret keeps the stored value.
        stored["providers"]["openrouter"]["api_key"] = ""
        kept = await api.put("/config", json=stored, headers=headers)
        assert kept.status_code == 200 and KEY not in kept.text

        started = await api.post("/session/start", json=START, headers=headers)
        session_id = started.json()["session_id"]
        openings = await api.post(f"/session/{session_id}/opening-suggestions", headers=headers)
        assert openings.status_code == 200, openings.text
        assert len(seen) == 1
        assert str(seen[0].url) == COMPLETIONS
        assert seen[0].headers["authorization"] == f"Bearer {KEY}"
        assert seen[0].headers["x-title"] == "Alex Tavern"
        body = json.loads(seen[0].content)
        assert body["model"] == "deepseek/deepseek-chat"
        assert body["response_format"]["json_schema"]["name"] == "scenario_opening_suggestions"

        evidence = await api.get(f"/session/{session_id}/debug_log")
        assert evidence.status_code == 200 and KEY not in evidence.text
        assert KEY not in (await api.get("/config")).text
