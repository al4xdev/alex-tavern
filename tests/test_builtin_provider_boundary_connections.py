"""Actual built-in resources at relative-client and nonrefreshable HTTP boundaries."""

import json
from copy import deepcopy
from dataclasses import replace

import httpx
import pytest
from test_builtin_provider_connections import Kind, Sink, fixture, initial
from test_llm_exchange_connections import Bytes

from backend_logic.llm.call.contracts import CallError, Recorded
from backend_logic.llm.call.run import run
from backend_logic.llm.exchange.contracts import StatusFailure
from backend_logic.llm.providers.deepseek.definition import Provider as DeepSeek
from backend_logic.llm.providers.llama_cpp.definition import Provider as Llama
from backend_logic.llm.request.contracts import AdapterInput, PreparedRequest, RequestBody
from backend_logic.llm.request.contracts import Fresh as FreshRequest
from backend_logic.llm.request.prepare.run import run as prepare_request
from backend_logic.llm.target.contracts import ApiBase
from backend_logic.llm.target.run import run as target
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.providers.contracts import Registry


async def test_explicit_authorized_relative_client_does_not_invent_a_configured_host() -> None:
    case = fixture("llama_cpp", "schema", True)
    item, sink = initial(case), Sink()
    configured = item.target.defaults.provider.settings.api_base
    item.target.api_base = ApiBase("")
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url == "http://localhost:8888/lease/v1/chat/completions"
        assert (
            request.content
            == json.dumps(case.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        assert "authorization" not in request.headers
        return httpx.Response(200, stream=Bytes(json.dumps(case.envelope).encode()))

    # This caller supplies and authorizes the local base. No runtime factory is implied.
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://localhost:8888/lease"
    ) as client:
        result = await run(
            item,
            registry=Registry((case.provider,)),
            client=client,
            sink=sink,
        )
        assert not client.is_closed
    assert len(requests) == 1 and result.exchange.extracted.content == case.content
    assert item.target.defaults.provider.settings.api_base == configured
    assert sink.events[-1].request.api_base == ""
    assert sink.events[-1].request.destination_kind == "client_relative"
    assert sink.events[-1].request.destination == "/v1/chat/completions"


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
@pytest.mark.parametrize("status", [401, 403])
async def test_static_provider_credentials_never_refresh_or_regenerate_auth_failures(
    kind: Kind, status: int
) -> None:
    case = fixture(kind, "object", False)
    item, sink = replace(initial(case), retries=3), Sink()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert (
            request.content
            == json.dumps(case.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        return httpx.Response(status, stream=Bytes(b'{"error":"synthetic rejection"}'))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(CallError) as failed:
            await run(
                item,
                registry=Registry((case.provider,)),
                client=client,
                sink=sink,
            )
    recovery = failed.value.recovery
    assert len(requests) == recovery.attempt_count == len(recovery.authorizations) == 1
    assert not recovery.refresh_used and recovery.result is None
    assert isinstance(recovery.attempts[0].failure, StatusFailure)
    assert recovery.attempts[0].failure.status == status
    assert [event.phase for event in sink.events] == [
        "pre_credentials",
        "pre_dispatch",
        "post_dispatch",
    ]


@pytest.mark.parametrize("kind", ["deepseek", "llama_cpp"])
async def test_authorized_recorded_budget_and_cache_edits_are_not_fresh_policy(
    monkeypatch: pytest.MonkeyPatch, kind: Kind
) -> None:
    case = fixture(kind, "schema", True)
    item, sink = initial(case), Sink()
    configuration = target(item.target, policy=case.provider)
    archived = prepare_request(
        FreshRequest(configuration.target, case.declared, case.response, TokenCount(32), ""),
        adapter=case.provider,
    )
    body = deepcopy(archived.request.body)
    # This fixture owns its synthetic edit authorization; the constructor is not proof.
    body["max_tokens"] = 32
    if kind == "llama_cpp":
        body["cache_prompt"] = False
    else:
        assert archived.request.output_tokens == 8192
        body["reasoning_effort"] = "high"
    edited = replace(archived.request, body=RequestBody(body), output_tokens=TokenCount(32))
    item = replace(item, request=Recorded(edited, archived.response))

    def forbidden(provider: DeepSeek | Llama, initial: AdapterInput) -> PreparedRequest:
        raise AssertionError("Recorded input must never be re-adapted")

    monkeypatch.setattr(type(case.provider), "prepare", forbidden)

    def handle(request: httpx.Request) -> httpx.Response:
        assert (
            request.content == json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        return httpx.Response(200, stream=Bytes(json.dumps(case.envelope).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(
            item,
            registry=Registry((case.provider,)),
            client=client,
            sink=sink,
        )
    assert result.exchange.extracted.content == case.content
    assert sink.events[-1].request.output_tokens == 32
    assert sink.events[-1].request.body == body
    assert all(record.submitted_messages is None for record in sink.events)


@pytest.mark.parametrize(
    "base",
    [
        "http://[2001:4860:4860::8888]",
        "http://outside。invalid",
        "http://outside%2Einvalid",
        "http://username:password@localhost:8888/v1",
        "http://134744072",
        "http://0x08080808",
        "http://01002004010",
        "http://4294967296",
        "http://0x100000000",
    ],
)
async def test_local_endpoint_rejection_precedes_journal_and_auth(base: str) -> None:
    case = fixture("llama_cpp", "object", False)
    item, sink = initial(case), Sink()
    item.target.api_base = ApiBase(base)

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("Unsafe endpoint must not reach transport")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(CallError) as failed:
            await run(
                item,
                registry=Registry((case.provider,)),
                client=client,
                sink=sink,
            )
    assert failed.value.recovery.authorizations == ()
    assert sink.events == []


@pytest.mark.parametrize(
    "base",
    [
        "http://2130706433/v1",
        "http://0x7f000001/v1",
        "http://017700000001/v1",
    ],
)
async def test_private_numeric_aliases_remain_unrewritten_and_admissible(base: str) -> None:
    case = fixture("llama_cpp", "text", False)
    case.base = ApiBase(base)
    item, sink = initial(case), Sink()

    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == base + "/chat/completions"
        assert (
            request.content
            == json.dumps(case.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        return httpx.Response(200, stream=Bytes(json.dumps(case.envelope).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await run(
            item,
            registry=Registry((case.provider,)),
            client=client,
            sink=sink,
        )
    assert result.exchange.extracted.content == ""
    assert sink.events[-1].request.api_base == base
