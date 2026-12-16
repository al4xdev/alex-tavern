"""Confirmed response credentials cross the real call/evidence barrier, never public DTOs."""

import json
from dataclasses import replace
from http.cookies import SimpleCookie

import httpx
import pytest
from provider_binding_fakes import ProviderFake
from test_llm_exchange_connections import Adapter, Bytes
from test_logical_call_connections import Extractor, Policy, Resolver, Sink, initial
from test_logical_call_policy_connections import recovery as attempt_recovery

from backend_logic.llm.call import run as calling
from backend_logic.llm.call.contracts import EvidenceError
from backend_logic.llm.call.pipeline import Pipe, _header_secrets
from backend_logic.llm.credentials.contracts import Credentials
from backend_logic.llm.transport.contracts import ByteCount, CaptureResultError, Header, StatusCode
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import JsonValue


def envelope(raw: str) -> bytes:
    body: JsonValue = {"choices": [{"message": {"content": raw}}], "debug_token": "grant-1"}
    return json.dumps(body).encode()


@pytest.mark.parametrize("retry_after_refresh", [False, True])
async def test_new_response_cookie_is_redacted_across_refresh_and_generation_retry(
    retry_after_refresh: bool,
) -> None:
    old, new = "cookie-old-secret", "cookie-new-secret"
    final_value: dict[str, str] = {"speech": f"visible {old} and {new}"}
    final_content = json.dumps(final_value)
    malformed_content = f"not JSON: {old} and {new}"
    extractor = Extractor(
        (malformed_content, final_content) if retry_after_refresh else (final_content,)
    )
    resolver = Resolver(("grant", "grant", "grant") if retry_after_refresh else ("grant", "grant"))
    sink = Sink()
    provider = ProviderFake(Policy(), Adapter(), resolver, extractor)
    requests: list[httpx.Request] = []
    sleeps: list[float] = []
    denied_value: dict[str, str] = {"speech": f"denied {old}"}
    first_body = envelope(json.dumps(denied_value))

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handle(request: httpx.Request) -> httpx.Response:
        index = len(requests)
        requests.append(request)
        assert "cookie" not in request.headers
        assert request.headers["Authorization"] == f"Bearer grant-{index + 1}"
        if index == 0:
            return httpx.Response(
                401,
                headers={"Set-Cookie": f"session_cookie={old}; Path=/; HttpOnly"},
                stream=Bytes(first_body),
            )
        assert client.cookies.get("ambient") == "client-owned-cookie"
        assert client.cookies.get("session_cookie") == (old if index == 1 else new)
        raw = malformed_content if retry_after_refresh and index == 1 else final_content
        return httpx.Response(
            200,
            headers={"Set-Cookie": f"session_cookie={new}; Path=/; HttpOnly"},
            stream=Bytes(envelope(raw)),
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), cookies={"ambient": "client-owned-cookie"}
    ) as client:
        result = await calling.run(
            initial(),
            registry=Registry((provider,)),
            client=client,
            sink=sink,
            sleep=sleep,
        )
        assert not client.is_closed
        assert client.cookies.get("session_cookie") == new
        assert client.cookies.get("ambient") == "client-owned-cookie"
    assert len(requests) == (3 if retry_after_refresh else 2)
    assert sleeps == ([0.5] if retry_after_refresh else [])
    assert result.recovery.refresh_used and provider.preparations == 1
    assert result.exchange.extracted.content == final_content
    assert result.exchange.captured.body == envelope(final_content)
    first = result.recovery.attempts[0].captured
    assert first is not None and first.body == first_body
    assert Header("set-cookie", f"session_cookie={old}; Path=/; HttpOnly") in first.headers
    posts = [record for record in sink.events if record.phase == "post_dispatch"]
    assert len(posts) == len(requests)
    for record in posts:
        response = record.response
        assert response is not None and response.body is not None
        assert old not in response.body and new not in response.body
        if response.content is not None:
            assert old not in response.content and new not in response.content
        assert "[REDACTED]" in response.body
    last = posts[-1].response
    assert last is not None and last.content == '{"speech": "visible [REDACTED] and [REDACTED]"}'
    assert resolver.rejected[1] is not None
    assert resolver.rejected[1].sensitive_values == ("grant-1",)


@pytest.mark.parametrize(
    "name,value,secret",
    [
        ("Authorization", "Bearer response-auth-secret", "response-auth-secret"),
        ("pRoXy-AuThOrIzAtIoN", "Basic response-proxy-secret", "response-proxy-secret"),
        ("X-Api-Key", "response-api-secret", "response-api-secret"),
        ("Cookie", 'session="quoted response secret"', "quoted response secret"),
        ("Set-Cookie", r'session="quoted\073response"; Path=/; HttpOnly', "quoted;response"),
    ],
)
async def test_confirmed_standard_headers_redact_echo_without_mutating_private_result(
    name: str,
    value: str,
    secret: str,
) -> None:
    content: dict[str, str] = {"speech": "echo " + secret}
    raw = json.dumps(content)
    sink, extractor = Sink(), Extractor((raw,))

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={name: value}, stream=Bytes(envelope(raw)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await calling.run(
            initial(),
            registry=Registry(
                (ProviderFake(Policy(), Adapter(), Resolver(("grant",)), extractor),)
            ),
            client=client,
            sink=sink,
        )
        assert not client.is_closed
    assert result.exchange.extracted.content == raw
    assert result.exchange.captured.body == envelope(raw)
    response = sink.events[-1].response
    assert response is not None and response.body is not None and response.content is not None
    assert secret not in response.body and secret not in response.content
    assert "[REDACTED]" in response.body and "[REDACTED]" in response.content


@pytest.mark.parametrize(
    "cookie", ["secret-without-equals", 'session="unterminated', "=secret", "a[b]=secret", "   "]
)
async def test_invalid_response_cookie_after_admission_keeps_result_and_never_retries(
    cookie: str,
) -> None:
    requests: list[httpx.Request] = []
    sleeps: list[float] = []
    raw = '{"speech":"already generated"}'
    sink, extractor, resolver = Sink(), Extractor((raw,)), Resolver(("grant",))

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, headers={"Set-Cookie": cookie}, stream=Bytes(envelope(raw)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(EvidenceError) as failed:
            await calling.run(
                initial(),
                registry=Registry((ProviderFake(Policy(), Adapter(), resolver, extractor),)),
                client=client,
                sink=sink,
                sleep=sleep,
            )
        assert not client.is_closed
    recovery = failed.value.recovery
    assert recovery.result is not None
    assert recovery.result.extracted.content == raw
    assert recovery.result.captured.body == envelope(raw)
    assert recovery.attempts[-1].admitted is not None
    assert recovery.pending_evidence_phase == "post_dispatch"
    assert recovery.pending_evidence is None and recovery.scope == "evidence"
    assert str(failed.value) == "LLM evidence failed"
    assert len(requests) == extractor.calls == len(resolver.rejected) == 1
    assert sleeps == []
    assert [record.phase for record in sink.events] == ["pre_credentials", "pre_dispatch"]


@pytest.mark.parametrize("header", ["Cookie", "Set-Cookie"])
@pytest.mark.parametrize(
    "cookie", ["secret-without-equals", 'session="unterminated', "=secret", "a[b]=secret", "   "]
)
def test_invalid_request_cookie_preserves_credentials_and_all_existing_secrets(
    header: str,
    cookie: str,
) -> None:
    pipe = Pipe()
    pipe.container.sensitive_values.add("configured-secret")
    pipe.remember_credentials(Credentials({"Cookie": "old=old-cookie"}, ("declared-old",), True))
    owned, secrets = pipe.container.credentials, set(pipe.container.sensitive_values)
    bad = Credentials({"Authorization": "Bearer must-not-stick", header: cookie}, ("new",), False)
    with pytest.raises(ValueError, match="^Invalid credential cookie header$"):
        pipe.remember_credentials(bad)
    assert pipe.container.credentials is owned
    assert pipe.container.sensitive_values == secrets


def test_standard_quoted_cookie_values_detach_and_repeated_headers_are_not_collapsed() -> None:
    pipe = Pipe()
    headers = {"Cookie": r'a="quoted\073secret"; b="space secret"; empty='}
    material = Credentials(headers, (), False)
    pipe.remember_credentials(material)
    assert pipe.container.sensitive_values == {headers["Cookie"], "quoted;secret", "space secret"}
    headers["Cookie"] = "a=caller-mutated"
    assert pipe.container.credentials is not None
    assert (
        pipe.container.credentials.headers["Cookie"]
        == r'a="quoted\073secret"; b="space secret"; empty='
    )
    assert _header_secrets(
        (
            Header("Set-Cookie", "same=first-secret; Path=/"),
            Header("set-cookie", "same=second-secret; Path=/other"),
        )
    ) == {
        "same=first-secret; Path=/",
        "same=second-secret; Path=/other",
        "first-secret",
        "second-secret",
    }


def test_empty_and_unrecognized_headers_add_no_secrets() -> None:
    assert (
        _header_secrets(
            (
                Header("Authorization", ""),
                Header("Proxy-Authorization", ""),
                Header("Cookie", ""),
                Header("Set-Cookie", ""),
                Header("X-Api-Key", ""),
                Header("X-Other", "public"),
            )
        )
        == set()
    )


def test_cookie_parser_failure_has_fixed_diagnostic_and_no_partial_assignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(parser: SimpleCookie, value: str) -> None:
        raise RuntimeError("private parser exception")

    pipe = Pipe()
    pipe.remember_credentials(Credentials({}, ("old-secret",), False))
    owned = pipe.container.credentials
    monkeypatch.setattr("http.cookies.SimpleCookie.load", fail)
    with pytest.raises(ValueError, match="^Invalid credential cookie header$"):
        pipe.remember_credentials(
            Credentials({"Cookie": "new=new-secret"}, ("new-declared",), True)
        )
    assert pipe.container.credentials is owned
    assert pipe.container.sensitive_values == {"old-secret"}


async def test_unconfirmed_capture_error_candidates_do_not_supply_header_secrets() -> None:
    resolver, extractor, sink = Resolver(("grant",)), Extractor(()), Sink()
    pipe = (
        Pipe.get(initial())
        .prepare(
            registry=Registry((ProviderFake(Policy(), Adapter(), resolver, extractor),)),
        )
        .estimate_input()
    )
    pipe.next_attempt()

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("no dispatch in this evidence-only segment")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        await pipe.authorize_once(resolver=resolver, client=client)
        candidate = httpx.Response(
            200, headers={"Set-Cookie": "candidate=unconfirmed-secret"}, content=b"candidate"
        )
        failure = CaptureResultError(candidate, (b"candidate",), ByteCount(9))
        pipe.container.last = replace(
            attempt_recovery(failure, "capture"),
            observation=pipe.observation(),
            status=StatusCode(200),
            received_bytes=ByteCount(9),
            closed=True,
        )
        pipe.container.scope = "exchange"
        await pipe.record("post_dispatch", sink=sink)
        assert not client.is_closed
    assert "unconfirmed-secret" not in pipe.container.sensitive_values
    assert "candidate=unconfirmed-secret" not in pipe.container.sensitive_values
    response = sink.events[-1].response
    assert (
        response is not None and response.body is None and response.body_omission == "not_captured"
    )
    assert response.failure_kind == "internal"
