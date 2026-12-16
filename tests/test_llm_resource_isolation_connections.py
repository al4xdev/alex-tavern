"""Dispatch mechanics only; runtime still owns provider/base authorization and transport."""

from dataclasses import replace

import httpx
import pytest
from test_llm_exchange_connections import Extractor, initial

from backend_logic.llm.exchange.contracts import ExchangeError
from backend_logic.llm.exchange.run import run
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    BoundRequest,
    ClientRelativeEndpoint,
)


@pytest.mark.parametrize("relative", [False, True])
async def test_generation_never_inherits_client_ambient_credentials_query_or_cookies(
    relative: bool,
) -> None:
    source = initial()
    if relative:
        source = replace(
            source,
            request=BoundRequest(
                replace(
                    source.request, destination=ClientRelativeEndpoint("/generate?explicit=yes")
                )
            ),
        )
    else:
        source = replace(
            source,
            request=BoundRequest(
                replace(
                    source.request,
                    destination=AbsoluteEndpoint("https://fixture.invalid/generate?explicit=yes"),
                )
            ),
        )
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url == "https://fixture.invalid/generate?explicit=yes"
        assert request.headers["authorization"] == "Bearer fixture-token"
        assert "cookie" not in request.headers and "x-ambient-secret" not in request.headers
        assert "ambient" not in request.url.params
        body: dict[str, str] = {"reason": "fixture"}
        return httpx.Response(403, json=body)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle),
        base_url="https://fixture.invalid/",
        headers={"X-Ambient-Secret": "ambient-private"},
        cookies={"ambient": "cookie-private"},
        params={"ambient": "query-private"},
    ) as client:
        with pytest.raises(ExchangeError):
            await run(source, client=client, extractor=Extractor('{"speech":"ok"}'))
        assert client.headers["x-ambient-secret"] == "ambient-private"
        assert client.cookies["ambient"] == "cookie-private"
        assert client.params["ambient"] == "query-private"
        assert not client.is_closed
    assert len(requests) == 1


@pytest.mark.parametrize(
    "base",
    [
        "https://fixture.invalid",
        "https://fixture.invalid/v1",
        "https://fixture.invalid/v1/",
        "https://fixture.invalid/%70refix/?a=b",
    ],
)
@pytest.mark.parametrize("path", ["/generate?x=1", "generate?x=1", "?x=1"])
async def test_relative_url_append_preserves_httpx_clean_client_semantics(
    base: str, path: str
) -> None:
    source = initial()
    source = replace(
        source,
        request=BoundRequest(replace(source.request, destination=ClientRelativeEndpoint(path))),
    )
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body: dict[str, str] = {"reason": "fixture"}
        return httpx.Response(403, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url=base) as client:
        expected = client.build_request("POST", path).url
        with pytest.raises(ExchangeError):
            await run(source, client=client, extractor=Extractor('{"speech":"ok"}'))
    assert [request.url for request in requests] == [expected]


@pytest.mark.parametrize("relative", [False, True])
async def test_url_userinfo_cannot_activate_httpx_implicit_basic_auth(relative: bool) -> None:
    source = initial()
    destination = (
        ClientRelativeEndpoint("/generate")
        if relative
        else AbsoluteEndpoint("https://url-user:url-secret@fixture.invalid/generate")
    )
    source = replace(source, request=BoundRequest(replace(source.request, destination=destination)))

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("userinfo must fail before entering send")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(forbidden),
        base_url="https://url-user:url-secret@fixture.invalid",
    ) as client:
        with pytest.raises(ExchangeError) as failed:
            await run(source, client=client, extractor=Extractor('{"speech":"ok"}'))
    assert not failed.value.recovery.dispatched
    assert "url-secret" not in str(failed.value)
