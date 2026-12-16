"""Logical owner boundaries: preflight, recorded origin and cancellation effects."""

import asyncio
import json
from dataclasses import replace
from typing import Self

import httpx
import pytest
from provider_binding_fakes import ProviderFake
from test_llm_exchange_connections import Adapter, Bytes
from test_llm_exchange_connections import initial as prepared_fixture
from test_logical_call_connections import (
    Extractor,
    Policy,
    Resolver,
    Sink,
    finite_leaves,
    initial,
)

from backend_logic.llm.call.contracts import (
    CallCancelled,
    CallError,
    CallSetupError,
    Fresh,
    Recorded,
)
from backend_logic.llm.call.run import run
from backend_logic.llm.evidence.contracts import SchemaEvidence
from backend_logic.llm.request.contracts import (
    AdapterInput,
    JsonObject,
    JsonSchema,
    PreparedRequest,
    RequestBody,
    SchemaName,
    Text,
)
from backend_logic.llm.response.parse.contracts import TextOutput
from backend_logic.llm.structured.admit.contracts import ValueOutput
from backend_logic.llm.structured.schema.contracts import SchemaDocument
from backend_logic.llm.structured.schema.decode.run import run as decode_schema
from backend_logic.llm.target.contracts import EffectiveTarget
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import JsonValue


@pytest.mark.parametrize("tokens", [-1, 0])
async def test_invalid_output_reservation_fails_before_credentials_and_journal(tokens: int) -> None:
    source = initial()
    assert isinstance(source.request, Fresh)
    source = replace(source, request=replace(source.request, output_tokens=TokenCount(tokens)))
    resolver, sink = Resolver(("grant",)), Sink()
    provider = ProviderFake(Policy(), Adapter(), resolver, Extractor(()))

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("preflight must not send")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(CallError) as failed:
            await run(
                source,
                registry=Registry((provider,)),
                client=client,
                sink=sink,
            )
    assert failed.value.recovery.attempt_count == 0
    assert provider.preparations == 0
    assert resolver.rejected == [] and sink.events == []


async def test_effective_output_above_context_is_sent_without_invented_global_gate() -> None:
    source = initial()
    expanded = TokenCount(source.target.defaults.provider.settings.context_max + 1)

    class ExpandingAdapter(Adapter):
        def prepare(self, item: AdapterInput) -> PreparedRequest:
            candidate = super().prepare(item)
            return replace(
                candidate,
                output_tokens=expanded,
                body=RequestBody({**candidate.body, "max_tokens": expanded}),
            )

        def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
            super().verify(prepared, target=target)
            assert prepared.body["max_tokens"] == prepared.output_tokens == expanded

    resolver, sink = Resolver(("grant",)), Sink()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert f'"max_tokens":{expanded}'.encode() in request.content
        body: JsonValue = {
            "choices": [{"message": {"content": '{"speech":"ok"}'}}],
            "debug_token": "grant-1",
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(
            source,
            registry=Registry(
                (
                    ProviderFake(
                        Policy(), ExpandingAdapter(), resolver, Extractor(('{"speech":"ok"}',))
                    ),
                )
            ),
            client=client,
            sink=sink,
        )
    assert result.recovery.attempt_count == len(requests) == len(resolver.rejected) == 1
    assert sink.events[-1].request.output_tokens == expanded
    assert sink.events[-1].request.body["max_tokens"] == expanded
    assert expanded > source.target.defaults.provider.settings.context_max


async def test_snapshot_failure_does_not_export_callback_exception_text() -> None:
    class BrokenResponse(JsonObject):
        def __deepcopy__(self, memo: dict[int, object]) -> Self:
            raise ValueError("config-secret")

    source = initial()
    assert isinstance(source.request, Fresh)
    source = replace(source, request=replace(source.request, response=BrokenResponse()))
    resolver, sink = Resolver(("grant",)), Sink()

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("snapshot must not send")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(CallSetupError) as failed:
            await run(
                source,
                registry=Registry((ProviderFake(Policy(), Adapter(), resolver, Extractor(())),)),
                client=client,
                sink=sink,
            )
    assert not failed.value.dispatched and "config-secret" not in str(failed.value)
    assert resolver.rejected == [] and sink.events == []


@pytest.mark.parametrize("finite", [True, False])
async def test_recorded_request_preserves_body_and_does_not_fabricate_submitted_input(
    monkeypatch: pytest.MonkeyPatch,
    finite: bool,
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    archived = prepared_fixture()
    source = replace(initial(), request=Recorded(archived.request, archived.response), retries=0)
    resolver, sink = Resolver(("grant",)), Sink()
    requests: list[httpx.Request] = []

    class RecordedAdapter(Adapter):
        def prepare(self, item: AdapterInput) -> PreparedRequest:
            raise AssertionError("Recorded request must not be adapted")

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert (
            request.content
            == json.dumps(archived.request.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        body: JsonValue = {
            "choices": [{"message": {"content": '{"speech":"ok"}'}}],
            "debug_token": "grant-1",
        }
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(
            source,
            registry=Registry(
                (
                    ProviderFake(
                        Policy(), RecordedAdapter(), resolver, Extractor(('{"speech":"ok"}',))
                    ),
                )
            ),
            client=client,
            sink=sink,
        )
    assert result.recovery.attempt_count == len(requests) == 1
    assert [record.phase for record in sink.events] == [
        "pre_credentials",
        "pre_dispatch",
        "post_dispatch",
    ]
    assert all(record.submitted_messages is None for record in sink.events)


@pytest.mark.parametrize("finite", [True, False])
async def test_generation_cancellation_is_not_retried_and_retains_authorization_and_send(
    monkeypatch: pytest.MonkeyPatch,
    finite: bool,
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    entered = asyncio.Event()
    resolver, sink = Resolver(("grant",)), Sink()
    requests: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        entered.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        task = asyncio.create_task(
            run(
                initial(),
                registry=Registry((ProviderFake(Policy(), Adapter(), resolver, Extractor(())),)),
                client=client,
                sink=sink,
            )
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(CallCancelled) as cancelled:
            await task
        assert not client.is_closed
    recovery = cancelled.value.recovery
    assert len(requests) == len(resolver.rejected) == len(recovery.attempts) == 1
    assert recovery.authorizations[0].outcome == "granted"
    assert recovery.attempts[0].dispatched and recovery.attempts[0].captured is None
    assert recovery.result is None and sink.events[-1].phase == "cancelled"


@pytest.mark.parametrize("structured", [False, True])
async def test_logical_owner_preserves_text_and_semantic_scalar_schema(structured: bool) -> None:
    source = initial()
    assert isinstance(source.request, Fresh)
    response = (
        JsonSchema(SchemaName("speech-contract"), decode_schema(SchemaDocument({"type": "string"})))
        if structured
        else Text()
    )
    source = replace(source, request=replace(source.request, response=response), retries=0)
    raw = '"—raw–"' if structured else "—raw–"
    resolver, sink = Resolver(("grant",)), Sink()

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = {"choices": [{"message": {"content": raw}}], "debug_token": "grant-1"}
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(
            source,
            registry=Registry((ProviderFake(Policy(), Adapter(), resolver, Extractor((raw,))),)),
            client=client,
            sink=sink,
        )
    assert result.exchange.extracted.content == raw
    admitted = result.exchange.admitted
    if structured:
        assert isinstance(admitted, ValueOutput) and admitted.value == "—raw–"
        schema_record = sink.events[-1].request.response
        assert isinstance(schema_record, SchemaEvidence)
        assert schema_record.definition == {"type": "string"}
    else:
        assert isinstance(admitted, TextOutput) and admitted.content == raw
        assert isinstance(sink.events[-1].request.response, Text)
    assert sink.events[-1].response is not None
    assert sink.events[-1].response.received_bytes == result.exchange.receipt.received_bytes
    assert sink.events[-1].classification == "owner_private"
