"""Real single-dispatch/close leaves and recovery, with synthetic owner clients only."""

import asyncio
import json
from collections.abc import AsyncIterator, Generator, Mapping
from copy import deepcopy
from dataclasses import replace
from typing import Literal, Protocol

import httpx
import pytest
from test_llm_exchange_connections import Extractor, initial

from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.exchange.contracts import (
    ExchangeCancelled,
    ExchangeError,
    InternalFailure,
    StatusFailure,
    TransportFailure,
)
from backend_logic.llm.exchange.pipeline import Pipe
from backend_logic.llm.exchange.run import run
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    BoundRequest,
    ClientRelativeEndpoint,
)
from backend_logic.llm.response.parse.contracts import TextOutput
from backend_logic.llm.transport.contracts import StatusCode


class WireExtensions(Protocol):
    # HTTPX's external extension values are opaque here: compare, never interpret them
    # as domain records or permit its untyped annotation to propagate through tests.
    @property
    def extensions(self) -> Mapping[str, object]: ...


class Stream(httpx.AsyncByteStream):
    def __init__(
        self,
        mode: Literal["normal", "read_error", "cancel"] = "normal",
        *,
        close_error: bool = False,
    ) -> None:
        self.mode = mode
        self.close_error = close_error
        self.reads = 0
        self.closes = 0
        self.entered = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.reads += 1
        self.entered.set()
        if self.mode == "cancel":
            await asyncio.Event().wait()
        if self.mode == "read_error":
            yield b'{"choices":'
            raise httpx.ReadError("private read detail")
        yield b'{"choices":[{"message":{"content":"visible reply"}}]}'

    async def aclose(self) -> None:
        self.closes += 1
        if self.close_error:
            raise RuntimeError("private close detail")


@pytest.mark.parametrize(
    "destination,base,expected",
    [
        (
            AbsoluteEndpoint("https://fixture.invalid/generate"),
            "",
            "https://fixture.invalid/generate",
        ),
        (
            AbsoluteEndpoint("https://fixture.invalid/generate"),
            "https://owner.invalid/prefix/",
            "https://fixture.invalid/generate",
        ),
        (
            ClientRelativeEndpoint("/generate"),
            "https://owner.invalid/prefix/",
            "https://owner.invalid/prefix/generate",
        ),
        (
            ClientRelativeEndpoint("generate"),
            "https://owner.invalid/prefix/",
            "https://owner.invalid/prefix/generate",
        ),
    ],
)
async def test_one_post_uses_bound_body_credentials_client_base_and_timeout(
    destination: AbsoluteEndpoint | ClientRelativeEndpoint, base: str, expected: str
) -> None:
    source = initial("text")
    source = replace(source, request=BoundRequest(replace(source.request, destination=destination)))
    before = deepcopy(source)
    stream = Stream()
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        assert request.method == "POST" and str(request.url) == expected
        assert (
            request.content
            == json.dumps(before.request.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        assert request.headers["Authorization"] == "Bearer fixture-token"
        wire: WireExtensions = request
        assert wire.extensions["timeout"] == {
            "connect": 3.0,
            "read": 3.0,
            "write": 3.0,
            "pool": 3.0,
        }
        assert b"session-private" not in request.content
        assert b"operation-private" not in request.content
        return httpx.Response(200, stream=stream)

    extractor = Extractor("visible reply")
    async with httpx.AsyncClient(base_url=base, transport=httpx.MockTransport(handle)) as client:
        output = await run(source, client=client, extractor=extractor)
        assert not client.is_closed
    assert source == before
    assert len(received) == stream.reads == stream.closes == len(extractor.calls) == 1
    assert isinstance(output.admitted, TextOutput)
    assert output.admitted.content == "visible reply"
    assert output.receipt.dispatched and output.receipt.closed
    assert output.receipt.status == 200 and not output.receipt.close_failed


@pytest.mark.parametrize(
    "field,value",
    [
        ("session_id", ""),
        ("session_id", "  "),
        ("session_id", 4),
        ("agent", "\t"),
        ("agent", None),
        ("turn_number", -1),
        ("turn_number", True),
        ("turn_number", 1.0),
        ("attempt", 0),
        ("attempt", True),
        ("attempt", 1.0),
        ("guard_retry", -1),
        ("guard_retry", False),
        ("guard_retry", 0.0),
        ("operation_id", 5),
    ],
)
async def test_invalid_observation_fails_before_post(
    field: str, value: str | int | float | None
) -> None:
    source = initial("text")
    # Deliberately corrupt a copied typed record to exercise runtime boundary guards.
    object.__setattr__(source.observation, field, value)

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid metadata must not dispatch")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(ExchangeError) as caught:
            await run(source, client=client, extractor=Extractor("unused"))
        assert not client.is_closed
    recovery = caught.value.recovery
    assert recovery.failure == InternalFailure("prepare")
    assert not recovery.dispatched and not recovery.closed and not recovery.close_failed
    assert recovery.status is None and recovery.captured is None


@pytest.mark.parametrize("value", [0, -1, True, False, float("nan"), float("inf"), "3", None])
async def test_invalid_timeout_fails_before_post(value: str | int | float | None) -> None:
    source = initial("text")
    # TimeoutSeconds is a static brand, not proof of finite positive runtime material.
    object.__setattr__(source, "timeout", value)

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid timeout must not dispatch")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(ExchangeError) as caught:
            await run(source, client=client, extractor=Extractor("unused"))
    assert caught.value.recovery.failure == InternalFailure("prepare")
    assert not caught.value.recovery.dispatched


@pytest.mark.parametrize(
    "destination,base",
    [
        (ClientRelativeEndpoint("/generate"), ""),
        (ClientRelativeEndpoint("https://other.invalid/generate"), "https://owner.invalid/"),
        (ClientRelativeEndpoint("//other.invalid/generate"), "https://owner.invalid/"),
        (ClientRelativeEndpoint("https:generate"), "https://owner.invalid/"),
        (ClientRelativeEndpoint("http:///generate"), "https://owner.invalid/"),
        (AbsoluteEndpoint("/generate"), "https://owner.invalid/"),
    ],
)
async def test_missing_base_or_disguised_relative_authority_never_dispatches(
    destination: AbsoluteEndpoint | ClientRelativeEndpoint, base: str
) -> None:
    source = initial("text")
    source = replace(source, request=BoundRequest(replace(source.request, destination=destination)))

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid destination must not dispatch")

    async with httpx.AsyncClient(base_url=base, transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(ExchangeError) as caught:
            await run(source, client=client, extractor=Extractor("unused"))
    assert caught.value.recovery.failure == InternalFailure("prepare")
    assert not caught.value.recovery.dispatched and caught.value.recovery.status is None


@pytest.mark.parametrize("status", [302, 401, 403, 429])
async def test_status_never_redirects_refreshes_or_retries(status: int) -> None:
    stream = Stream()
    received: list[httpx.Request] = []
    extractor = Extractor("unused")

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(status, stream=stream, headers={"Location": "https://other.invalid/"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as client:
        with pytest.raises(ExchangeError) as caught:
            await run(initial("text"), client=client, extractor=extractor)
        assert not client.is_closed
    recovery = caught.value.recovery
    assert recovery.failure == StatusFailure(StatusCode(status))
    assert recovery.dispatched and recovery.closed and not recovery.close_failed
    assert recovery.status == status and recovery.captured is not None
    assert recovery.extracted is None and recovery.admitted is None
    assert len(received) == stream.reads == stream.closes == 1
    assert extractor.calls == []


@pytest.mark.parametrize("timeout", [False, True])
async def test_send_failure_retains_entry_to_dispatch_without_retry(timeout: bool) -> None:
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        if timeout:
            raise httpx.ReadTimeout("private timeout")
        raise httpx.ConnectError("private connect detail")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ExchangeError) as caught:
            await run(initial("text"), client=client, extractor=Extractor("unused"))
        assert not client.is_closed
    recovery = caught.value.recovery
    assert recovery.failure == TransportFailure("timeout" if timeout else "request")
    assert recovery.dispatched and recovery.phase == "dispatch"
    assert recovery.status is None and recovery.captured is None and not recovery.closed
    assert len(received) == 1 and "private" not in str(caught.value)


@pytest.mark.parametrize("close_error", [False, True])
async def test_partial_read_error_preserves_status_and_separate_close_failure(
    close_error: bool,
) -> None:
    stream = Stream("read_error", close_error=close_error)
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ExchangeError) as caught:
            await run(initial("text"), client=client, extractor=Extractor("unused"))
        assert not client.is_closed
    recovery = caught.value.recovery
    assert recovery.failure == TransportFailure("request")
    assert recovery.dispatched and recovery.status == 200 and recovery.phase == "capture"
    assert recovery.captured is None and recovery.received_bytes is None
    assert recovery.close_failed is close_error and recovery.closed is not close_error
    assert len(received) == stream.reads == stream.closes == 1
    assert "private" not in str(caught.value)


async def test_stream_cancellation_closes_response_and_retains_effects() -> None:
    stream = Stream("cancel")
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        task = asyncio.create_task(
            run(initial("text"), client=client, extractor=Extractor("unused"))
        )
        await stream.entered.wait()
        task.cancel()
        with pytest.raises(ExchangeCancelled) as caught:
            await task
        assert not client.is_closed
    recovery = caught.value.recovery
    assert recovery.dispatched and recovery.status == 200 and recovery.closed
    assert recovery.phase == "capture" and not recovery.close_failed
    assert recovery.captured is None and recovery.admitted is None
    assert len(received) == stream.reads == stream.closes == 1


async def test_explicit_close_failure_after_admission_keeps_result_without_resending() -> None:
    class FinalCloseFailure(httpx.Response):
        close_calls = 0

        async def aclose(self) -> None:
            self.close_calls += 1
            if self.close_calls == 2:
                # HTTPX already closed after EOF; the owning leaf must still await close.
                raise RuntimeError("private close detail")
            await super().aclose()

    stream = Stream()
    response = FinalCloseFailure(200, stream=stream)
    received: list[httpx.Request] = []
    extractor = Extractor("visible reply")

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ExchangeError) as caught:
            await run(initial("text"), client=client, extractor=extractor)
        assert not client.is_closed
    recovery = caught.value.recovery
    assert recovery.dispatched and recovery.status == 200 and recovery.close_failed
    assert not recovery.closed and recovery.failure is None and recovery.phase == "admit"
    assert isinstance(recovery.admitted, TextOutput)
    assert recovery.admitted.content == "visible reply" and recovery.extracted is not None
    assert recovery.captured is not None and len(received) == len(extractor.calls) == 1
    assert response.close_calls == 2 and stream.closes == 1


async def test_open_stage_guards_and_snapshot_are_not_a_second_generation_path() -> None:
    source = initial("text")
    headers = {"Authorization": "Bearer fixture-token"}
    source = replace(source, credentials=Credentials(headers, ("fixture-token",), True))
    before = deepcopy(source)
    pipe = Pipe.get(source)
    # Mutation after snapshot must not reach the already-bound private wire input.
    source.request.body.clear()
    headers["Authorization"] = "Bearer later-token"
    received: list[httpx.Request] = []
    stream = Stream()

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        assert pipe.container.dispatched and pipe.container.phase == "dispatch"
        assert request.headers["Authorization"] == "Bearer fixture-token"
        assert (
            request.content
            == json.dumps(before.request.body, ensure_ascii=False, separators=(",", ":")).encode()
        )
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        for unfinished in (Pipe(), pipe):
            with pytest.raises(RuntimeError):
                await unfinished.open_response(client=client)
        pipe.begin(clock=lambda: 0.0)
        pipe.container.phase = "capture"
        with pytest.raises(RuntimeError):
            await pipe.open_response(client=client)
        pipe.container.phase = "prepare"
        await pipe.open_response(client=client)
        assert pipe.container.status == 200 and pipe.container.response is not None
        with pytest.raises(RuntimeError):
            await pipe.open_response(client=client)
        await pipe.close_response()
        await pipe.close_response()
        assert pipe.container.closed and not client.is_closed
    assert len(received) == stream.closes == 1 and stream.reads == 0
    empty = Pipe()
    await empty.close_response()
    assert not empty.container.closed


async def test_client_auth_flow_is_disabled_without_mutating_owner_client() -> None:
    class ForbiddenAuth(httpx.Auth):
        calls = 0

        def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response]:
            self.calls += 1
            raise AssertionError("Owner client auth flow must not run")

    auth = ForbiddenAuth()
    source = initial("text")
    before = deepcopy(source)
    stream = Stream()
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        assert request.headers["Authorization"] == "Bearer fixture-token"
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(auth=auth, transport=httpx.MockTransport(handle)) as client:
        output = await run(source, client=client, extractor=Extractor("visible reply"))
        assert client.auth is auth and not client.is_closed
    assert source == before and auth.calls == 0
    assert len(received) == stream.reads == stream.closes == 1
    assert output.receipt.dispatched and output.receipt.closed
