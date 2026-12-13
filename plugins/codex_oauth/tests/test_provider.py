"""The ChatGPT OAuth provider ports: preparation, the stream ledger and resolution."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
from backend_logic.extensions.codex_oauth import Provider
from backend_logic.extensions.codex_oauth.contracts import CATALOG_ENDPOINT, TOKEN_ENDPOINT
from backend_logic.extensions.codex_oauth.oauth.manager import OAuthManager
from openai_fakes import CLIENT, FakeOpenAI, grant, id_token
from test_oauth import login

from backend_logic.llm.credentials.contracts import CredentialRejectedError, ResolutionError
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    Fresh,
    JsonObject,
    JsonSchema,
    Message,
    PreparationError,
    PreparedRequest,
    Recorded,
    RequestBody,
    ResponseContract,
    SchemaName,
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
from backend_logic.llm.transport.envelope.contracts import (
    DoneSignal,
    Event,
    EventName,
    JsonEnvelope,
    JsonPayload,
    SseEnvelope,
)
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
    SentenceCount,
    TimeoutSeconds,
    TokenCount,
    WordCount,
)
from backend_logic.storage.files import JsonValue

MODEL = ModelName("gpt-5.1-codex")
TARGET = EffectiveTarget(
    ProviderId("codex_oauth"), MODEL, ApiBase("https://api.openai.com/v1"), False
)
SCHEMA = SchemaDocument(
    {
        "type": "object",
        "properties": {"speech": {"type": "string"}},
        "required": ["speech"],
        "additionalProperties": False,
    }
)


def prepared(response: ResponseContract, target: EffectiveTarget = TARGET) -> PreparedRequest:
    messages = (Message("system", "Context only"), Message("user", "Visible."))
    fresh = Fresh(target, messages, response, TokenCount(4096), "English")
    return prepare(fresh, adapter=Provider()).request


def test_stream_body_uses_developer_role_and_never_sends_a_cap() -> None:
    request = prepared(JsonSchema(SchemaName("speech"), decode_schema(SCHEMA)))
    body = request.body
    assert request.destination == AbsoluteEndpoint("https://api.openai.com/v1/responses")
    assert request.envelope == "sse"
    assert set(body) == {"model", "input", "store", "stream", "text"}
    assert body["stream"] is True and body["store"] is False
    # The requested budget is evidence only: this plan route accepts no output cap.
    assert request.output_tokens == 4096
    assert body["text"] == {
        "format": {"type": "json_schema", "name": "speech", "schema": SCHEMA, "strict": True}
    }
    roles = [message.role for message in request.effective_messages if isinstance(message, Message)]
    assert roles == ["developer", "user"]
    assert body["input"] == [
        {"role": message.role, "content": message.content}
        for message in request.effective_messages
        if isinstance(message, Message)
    ]
    assert prepared(JsonObject()).body["text"] == {"format": {"type": "json_object"}}


@pytest.mark.parametrize(
    "change",
    [
        {"max_output_tokens": 64},
        {"max_tokens": 64},
        {"stream": False},
        {"store": True},
        {"model": "other"},
    ],
)
def test_recorded_bodies_cannot_add_a_cap_or_drift(change: dict[str, JsonValue]) -> None:
    request = prepared(JsonObject())
    tampered = replace(request, body=RequestBody({**request.body, **change}))
    replay = Recorded(TARGET, tampered, JsonObject())
    with pytest.raises(PreparationError):
        prepare(replay, adapter=Provider())
    assert prepare(Recorded(TARGET, request, JsonObject()), adapter=Provider()).request == request


def test_a_recorded_system_role_is_refused() -> None:
    request = prepared(JsonObject())
    edited = replace(
        request,
        effective_messages=(Message("system", "x"),),
        body=RequestBody({**request.body, "input": [{"role": "system", "content": "x"}]}),
    )
    with pytest.raises(PreparationError):
        Provider().verify(edited, target=TARGET)


def event(data: JsonValue, name: str | None = None) -> Event:
    kind = data.get("type") if isinstance(data, dict) else None
    return Event(EventName(name or str(kind)), JsonPayload(data))


def message(text: str, *, item_id: str = "msg_1", phase: str | None = None) -> dict[str, JsonValue]:
    item: dict[str, JsonValue] = {
        "id": item_id,
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text}],
    }
    if phase is not None:
        item["phase"] = phase
    return item


def done(item: JsonValue, index: int = 0) -> dict[str, JsonValue]:
    return {"type": "response.output_item.done", "output_index": index, "item": item}


COMPLETED: JsonValue = {
    "type": "response.completed",
    "response": {"id": "resp_1", "status": "completed", "output": [], "usage": {"total": 3}},
}


def stream(*events: JsonValue) -> SseEnvelope:
    return SseEnvelope(tuple(event(item) for item in events))


def test_final_text_comes_from_finalized_items_gated_by_completion() -> None:
    extracted = Provider().extract(
        stream(
            {"type": "response.created", "response": {"id": "resp_1", "status": "in_progress"}},
            {"type": "response.output_text.delta", "output_index": 1, "delta": "ignored"},
            done({"id": "rs_1", "type": "reasoning", "summary": []}, 0),
            done(message("commentary", item_id="msg_0", phase="commentary"), 2),
            done(message('{"speech": "hi"}'), 1),
            COMPLETED,
        )
    )
    assert extracted.content == '{"speech": "hi"}'
    assert extracted.usage == {"total": 3}
    assert extracted.cache_hit_tokens is None


def test_sparse_indexes_order_text_independently_of_arrival() -> None:
    extracted = Provider().extract(
        stream(done(message("b", item_id="m2"), 7), done(message("a", item_id="m1"), 3), COMPLETED)
    )
    assert extracted.content == "ab"


def completed_with(**changes: JsonValue) -> JsonValue:
    response = deepcopy(COMPLETED)
    assert isinstance(response, dict) and isinstance(response["response"], dict)
    response["response"].update(changes)
    return response


BROKEN_STREAMS: list[list[JsonValue]] = [
    # No completion, or an unsuccessful one.
    [done(message("x"))],
    [done(message("x")), completed_with(status="incomplete")],
    [done(message("x")), completed_with(error={"code": "x"})],
    # Failure, refusal and error events fail closed even after final text.
    [done(message("x")), {"type": "response.failed"}, COMPLETED],
    [done(message("x")), {"type": "response.refusal.delta", "delta": "no"}, COMPLETED],
    [done(message("x")), {"type": "error"}, COMPLETED],
    # Nothing may follow completion.
    [done(message("x")), COMPLETED, {"type": "response.output_text.delta"}],
    # Duplicate finalization and contradicting snapshots.
    [done(message("x")), done(message("x")), COMPLETED],
    [done(message("x")), completed_with(output=[message("other")])],
    # Terminal-only snapshot is never an extraction path.
    [completed_with(output=[message("x")])],
    # Identity disagreements.
    [{**done(message("x")), "item_id": "different"}, COMPLETED],
    [done(message("x"), 0), done(message("y", item_id="msg_2"), 0), COMPLETED],
    [
        {"type": "response.created", "response": {"id": "resp_2"}},
        done(message("x")),
        COMPLETED,
    ],
    # Finalized parts must corroborate their item.
    [
        done(message("x")),
        {
            "type": "response.output_text.done",
            "item_id": "msg_1",
            "content_index": 0,
            "text": "y",
        },
        COMPLETED,
    ],
    # Empty final text, refusal content and invalid items.
    [done(message("  ")), COMPLETED],
    [done(message("x", phase="commentary")), COMPLETED],
    [
        done(
            {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "refusal", "refusal": "no"}],
            }
        ),
        COMPLETED,
    ],
    [done({"id": "f", "type": "function_call", "status": "completed"}), COMPLETED],
    [done(message("x"), -1), COMPLETED],
]


@pytest.mark.parametrize("events", BROKEN_STREAMS)
def test_contradictory_or_unfinished_streams_fail_closed(events: list[JsonValue]) -> None:
    with pytest.raises(ExtractionError) as error:
        Provider().extract(stream(*events))
    assert error.value.code == "invalid_envelope"


def test_done_signal_mismatched_event_names_and_json_envelopes_fail() -> None:
    for envelope in (
        SseEnvelope((event(done(message("x"))), Event(EventName("message"), DoneSignal()))),
        SseEnvelope((event(done(message("x")), "other"), event(COMPLETED))),
        JsonEnvelope({"status": "completed", "output": [message("x")]}),
    ):
        with pytest.raises(ExtractionError):
            Provider().extract(envelope)
    # The default SSE event name `message` is accepted for any event type.
    assert (
        Provider()
        .extract(SseEnvelope((event(done(message("x")), "message"), event(COMPLETED, "message"))))
        .content
        == "x"
    )


def configuration(target: EffectiveTarget = TARGET) -> TargetConfiguration:
    settings = ProviderSettings(
        target.api_base,
        target.model,
        TokenCount(131072),
        TokenCount(8192),
        TokenCount(4096),
        WordCount(150),
        SentenceCount(3),
        TokenCount(2048),
        TimeoutSeconds(120.0),
    )
    application = ApplicationSettings(
        "English",
        CompactionPolicy(RecentTurnCount(4), False, ThresholdPercent(80)),
        AutoEventPolicy(False, Probability(0.0), Probability(0.0), Probability(0.0)),
        AutonomousBeatLimit(1),
        StoryDirection(False, False),
    )
    extension = Provider().admit_extension({}, common=settings)
    return TargetConfiguration(target, application, settings, {}, extension)


def test_resolution_checks_the_catalog_and_spends_one_recovery(tmp_path: Path) -> None:
    openai = FakeOpenAI()

    async def work() -> None:
        manager = OAuthManager(tmp_path / "oauth.json", client_factory=openai.client)
        await login(manager, openai)

        def source() -> OAuthManager:
            return manager

        provider = Provider(source)
        async with openai.client() as client:
            credentials = await provider.resolve(configuration(), client=client, rejected=None)
            assert credentials.headers == {"Authorization": "Bearer access-1"}
            assert "refresh-1" in credentials.sensitive_values
            assert credentials.refreshable is True
            with pytest.raises(ResolutionError):
                unlisted = replace(TARGET, model=ModelName("internal"))
                await provider.resolve(configuration(unlisted), client=client, rejected=None)

            openai.script(
                CATALOG_ENDPOINT,
                (401, {}),
                (200, {"models": [{"slug": MODEL, "display_name": "Codex", "visibility": "list"}]}),
            )
            with pytest.raises(CredentialRejectedError) as rejected:
                await provider.resolve(configuration(), client=client, rejected=None)
            openai.script(TOKEN_ENDPOINT, (200, grant("access-2", "refresh-2", id_token(None))))
            renewed = await provider.resolve(
                configuration(), client=client, rejected=rejected.value.credentials
            )
        assert renewed.headers == {"Authorization": "Bearer access-2"}
        assert {"access-1", "refresh-1", "access-2"} <= set(renewed.sensitive_values)
        assert CLIENT not in renewed.headers.values()

    asyncio.run(work())
